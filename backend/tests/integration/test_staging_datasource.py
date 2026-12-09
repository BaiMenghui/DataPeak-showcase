"""Integration rehearsal using a fresh, isolated PostgreSQL fixture database."""
import os
from decimal import Decimal
from pathlib import Path
import secrets

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
import pytest
from fastapi.testclient import TestClient

from app import main
from app.agent import graph, report_skill
from app.agent.state import new_state
from app.api import routes
from app.core.config import Settings
from app.database import executor, schema
from app.database.sql_guard import SQLGuard

_FIXTURE_DB = "datapeak_staging_rehearsal"
_ROOT = Path(__file__).resolve().parents[3]

_FIXTURE_DATA = """
INSERT INTO users(id,name,region) VALUES (1,'Buyer A','华东'),(2,'Buyer B','华南');
ALTER TABLE users ADD COLUMN private_reference text DEFAULT 'fixture-private';
INSERT INTO categories(id,name) VALUES (1,'Sample');
INSERT INTO products(id,name,category_id,price) VALUES (1,'脱敏商品',1,50.00);
INSERT INTO channels(id,name) VALUES (1,'线上样例'),(2,'线下样例');
INSERT INTO orders(id,user_id,order_time,status,channel_id) VALUES
    (1,1,CURRENT_DATE - INTERVAL '3 days','completed',1),
    (2,2,CURRENT_DATE - INTERVAL '5 days','pending',2),
    (3,2,CURRENT_DATE - INTERVAL '4 days','cancelled',1),
    (4,2,CURRENT_DATE - INTERVAL '6 days','refunded',2);
INSERT INTO order_items(id,order_id,product_id,quantity,unit_price) VALUES
    (1,1,1,2,50.00),(2,2,1,1,48.00),(3,3,1,1,500.00),(4,4,1,1,250.00);
INSERT INTO payments(order_id,paid_at,paid_amount,status) VALUES
    (1,CURRENT_DATE - INTERVAL '3 days',100,'success'),(2,CURRENT_DATE - INTERVAL '5 days',48,'success');
INSERT INTO inventory_snapshots(snapshot_date,warehouse,product_id,available_qty) VALUES
    (CURRENT_DATE-1,'华东仓',1,0),(CURRENT_DATE-2,'华东仓',1,12);
INSERT INTO shipments(order_id,shipped_at,delivered_at) VALUES
    (1,CURRENT_DATE - INTERVAL '60 hours',CURRENT_DATE - INTERVAL '36 hours'),(2,NULL,NULL);
ALTER TABLE orders RENAME COLUMN order_time TO purchased_at;
ALTER TABLE orders RENAME TO commerce_orders;
"""


def provision_staging(dsn: str, password: str) -> Settings:
    """Provision a synthetic test fixture only. Existing business schemas are preserved."""
    conninfo = conninfo_to_dict(dsn)
    if conninfo.get("dbname") != _FIXTURE_DB:
        raise ValueError("Expected the dedicated staging rehearsal database")
    role = "staging_reader"
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        if conn.execute(
            "SELECT current_database(), to_regnamespace('analytics') IS NOT NULL,"
            " to_regnamespace('fixture_private') IS NOT NULL"
        ).fetchone() != (_FIXTURE_DB, False, False):
            raise ValueError("The staging rehearsal database must be fresh")
        conn.execute("CREATE SCHEMA fixture_private")
        conn.execute("CREATE SCHEMA analytics")
        conn.execute("SET LOCAL search_path TO fixture_private, pg_catalog")
        conn.execute((_ROOT / "scripts/init_db/schema.sql").read_text(encoding="utf-8"))
        conn.execute(_FIXTURE_DATA)
        for table, columns in schema.ALLOWED_TABLES.items():
            if table == "orders":
                conn.execute("""
                    CREATE VIEW analytics.orders AS
                    SELECT id, user_id, purchased_at AS order_time, status, channel_id
                    FROM fixture_private.commerce_orders
                """)
            else:
                conn.execute(sql.SQL("CREATE VIEW analytics.{} AS SELECT {} FROM fixture_private.{}").format(
                    sql.Identifier(table), sql.SQL(", ").join(map(sql.Identifier, columns)), sql.Identifier(table),
                ))
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(role), sql.Literal(password)))
        conn.execute("REVOKE CREATE, TEMPORARY ON DATABASE datapeak_staging_rehearsal FROM PUBLIC")
        conn.execute("GRANT USAGE ON SCHEMA analytics TO staging_reader")
        conn.execute("GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO staging_reader")

    return Settings(
        data_source_mode="staging", data_source_schema="analytics", data_source_sslmode="disable",
        db_host=conninfo.get("host", "127.0.0.1"), db_port=int(conninfo.get("port", "5432")),
        postgres_db=_FIXTURE_DB, db_readonly_user=role, db_readonly_password=password,
        environment="development", db_max_return_rows=1000,
    )


@pytest.fixture(scope="module")
def staging():
    dsn = os.environ.get("DATAPEAK_STAGING_TEST_ADMIN_DSN")
    if not dsn:
        pytest.skip("Set DATAPEAK_STAGING_TEST_ADMIN_DSN for the isolated staging rehearsal")
    password = os.environ.get("DATAPEAK_STAGING_TEST_READER_PASSWORD") or secrets.token_urlsafe(24) + "@+/!"
    return dsn, provision_staging(dsn, password)


def test_staging_api_reconciles_with_the_private_source(staging, monkeypatch):
    dsn, settings = staging
    source = executor.ReadonlyExecutor(settings)
    for module in (main, routes, executor, graph, report_skill):
        monkeypatch.setattr(module, "get_data_source", lambda: source)
    monkeypatch.setattr(main, "settings", settings)
    with psycopg.connect(dsn) as conn:
        expected = conn.execute("""
            SELECT COUNT(DISTINCT o.id), SUM(i.quantity * i.unit_price)
            FROM fixture_private.commerce_orders o JOIN fixture_private.order_items i ON i.order_id = o.id
            WHERE o.purchased_at >= CURRENT_DATE - 30 AND o.purchased_at < CURRENT_DATE
              AND o.status IN ('completed', 'pending')
        """).fetchone()
    assert expected == (2, Decimal("148.00"))

    with TestClient(main.app) as client:
        assert client.get("/health").json()["data_source"] == "staging"
        assert source.get_schema().columns["orders"]["order_time"] == "timestamp without time zone"
        assert "private_reference" not in schema.get_schema_context()
        for question, value in zip(("最近30天订单量是多少？", "最近30天GMV是多少？"), expected):
            result = client.post("/query", json={"question": question, "session_id": "staging-test"}).json()
            assert result["status"] == "ok" and result["sql_valid"]
            assert Decimal(str(result["rows"][0][0])) == value
            assert result["chart_config"]["chart_type"] == "metric"
        def no_model_report(*args, **kwargs):
            raise AssertionError("External result rows must stay local")

        monkeypatch.setattr(report_skill, "_generate_report", no_model_report)
        generic = new_state("外部业务结果", "external-report")
        generic.update(query_plan={"source": "model"}, query_result=[["测试渠道", 2]], query_columns=["channel", "count"])
        report_skill.compose_report_narrative(generic)
        assert generic["answer"] == "查询成功，共返回 1 行数据。"
        assert not generic["errors"]

        records = graph.get_session_store().get_history("staging-test")
        assert records and all(not record["result_preview"] for record in records)
        query = source.execute("SELECT id FROM orders WHERE id > :minimum ORDER BY id", params={"minimum": 1})
        assert query.rows == [[2], [3], [4]] and query.data_source == "staging"
        assert query.duration_ms >= 0
        assert SQLGuard("analytics").validate("SELECT id FROM analytics.orders").allowed
        assert not SQLGuard("analytics").validate("SELECT id FROM public.orders").allowed
        assert not SQLGuard("analytics").validate("SELECT private_reference FROM analytics.users").allowed
        with psycopg.connect(
            host=settings.db_host, port=settings.db_port, dbname=settings.postgres_db,
            user=settings.db_readonly_user, password=settings.db_readonly_password,
        ) as reader:
            assert reader.execute("""
                SELECT has_schema_privilege('fixture_private', 'USAGE'),
                       has_table_privilege('analytics.orders', 'SELECT'),
                       has_table_privilege('analytics.orders', 'UPDATE'),
                       has_database_privilege(current_database(), 'TEMP')
            """).fetchone() == (False, True, False, False)


def test_external_startup_rejects_out_of_scope_grants(staging):
    dsn, settings = staging
    source = executor.ReadonlyExecutor(settings)
    with psycopg.connect(dsn) as admin:
        admin.execute("GRANT USAGE ON SCHEMA fixture_private TO staging_reader")
        admin.execute("GRANT SELECT ON fixture_private.users TO staging_reader")
    try:
        with pytest.raises(ValueError, match="业务投影以外"):
            source.get_schema()
    finally:
        with psycopg.connect(dsn) as admin:
            admin.execute("REVOKE SELECT ON fixture_private.users FROM staging_reader")
            admin.execute("REVOKE USAGE ON SCHEMA fixture_private FROM staging_reader")
        source.close()
