"""数据库初始化脚本（阶段 7，Docker 一键启动用，幂等）。

职责：建表 + 样例数据 + 只读账号。密码从环境变量读取，不硬编码。
由 backend 容器启动时（或手动）执行，可重复运行。
"""
import os

import psycopg
from psycopg import sql

from app.core.config import get_settings

SCRIPT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts", "init_db")


def _read(name: str) -> str:
    with open(os.path.join(SCRIPT_DIR, name), encoding="utf-8") as f:
        return f.read()


def main() -> None:
    settings = get_settings()
    if settings.data_source_mode != "demo" or settings.environment.lower() == "production":
        print("[init] demo initialization skipped for external or production data sources")
        return
    host = os.environ.get("DB_HOST", "db")
    port = int(os.environ.get("DB_PORT", "5432"))
    user = os.environ.get("POSTGRES_USER", "datapeak")
    password = os.environ.get("POSTGRES_PASSWORD", "datapeak_dev_password")
    db = os.environ.get("POSTGRES_DB", "datapeak")
    readonly_pwd = os.environ.get("DB_READONLY_PASSWORD", "datapeak_reader_dev_password")

    conn = psycopg.connect(host=host, port=port, dbname=db, user=user, password=password)
    conn.autocommit = True
    cur = conn.cursor()

    # 1. 建表（幂等：CREATE TABLE IF NOT EXISTS）
    cur.execute(_read("schema.sql"))
    print("[init] schema ready")

    # 2. 模拟业务数据（仅在空库时导入；seed_data.sql 由 scripts/seed/generate_data.py 生成）
    cur.execute("SELECT count(*) FROM users")
    if cur.fetchone()[0] == 0:
        cur.execute(_read("seed_data.sql"))
        print("[init] seed data imported")
    else:
        print("[init] seed data already exists, skip")

    if os.environ.get("ENVIRONMENT", "development").lower() != "production":
        if os.environ.get("DATAPEAK_SEED_TRAFFIC_DEMO", "true").lower() == "true":
            cur.execute(_read("seed_traffic.sql"))
            print("[init] traffic demo data ready")
        if os.environ.get("DATAPEAK_SEED_OPERATIONS_DEMO", "true").lower() == "true":
            cur.execute(_read("seed_operations.sql"))
            print("[init] operations demo data ready")

    # 3. 只读账号（幂等：不存在则创建，存在则更新密码）
    # 注意：ALTER/CREATE ROLE 的 PASSWORD 子句不支持参数化占位符（会报 $1 语法错误），
    # 用 sql.Literal 安全转义为字面量，避免 SQL 注入。
    role = sql.Identifier("datapeak_reader")
    pwd = sql.Literal(readonly_pwd)
    cur.execute("SELECT 1 FROM pg_roles WHERE rolname='datapeak_reader'")
    if cur.fetchone():
        cur.execute(sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(role, pwd))
    else:
        cur.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(role, pwd))
    cur.execute("ALTER ROLE datapeak_reader NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT")
    cur.execute("GRANT USAGE ON SCHEMA public TO datapeak_reader")
    cur.execute(
        "GRANT SELECT ON users, categories, products, channels, "
        "orders, order_items, payments, refunds, traffic_sessions, traffic_events, ad_spend, "
        "inventory_snapshots, shipments TO datapeak_reader"
    )
    print("[init] readonly user ready")

    conn.close()


if __name__ == "__main__":
    main()
