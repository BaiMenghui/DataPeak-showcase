"""Schema 读取模块（阶段 3）。

从 PostgreSQL 读取表名、字段名、类型，用于：
1. 注入 SQL 生成提示词（让模型只使用已知表字段）。
2. SQLGuard 的表/字段白名单校验。
"""
from __future__ import annotations

from dataclasses import dataclass
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

# 允许查询的（表, 列）白名单（手册第 6 章措施 4）
ALLOWED_TABLES: dict[str, list[str]] = {
    "users": ["id", "name", "region", "created_at"],
    "categories": ["id", "name"],
    "products": ["id", "name", "category_id", "price", "brand", "cost_price", "created_at"],
    "channels": ["id", "name"],
    "orders": ["id", "user_id", "order_time", "status", "channel_id"],
    "order_items": ["id", "order_id", "product_id", "quantity", "unit_price", "discount_amount"],
    "payments": ["id", "order_id", "paid_at", "paid_amount", "status"],
    "refunds": ["id", "order_id", "order_item_id", "refund_time", "refund_amount", "status"],
    "traffic_sessions": ["id", "user_id", "channel_id", "started_at", "order_id"],
    "traffic_events": ["session_id", "event_type", "occurred_at"],
    "ad_spend": ["spend_date", "channel_id", "amount"],
    "inventory_snapshots": ["snapshot_date", "warehouse", "product_id", "available_qty"],
    "shipments": ["order_id", "shipped_at", "delivered_at"],
}


def get_schema_context() -> str:
    """生成供模型使用的 Schema 描述文本（表 + 字段 + 类型 + 关系）。"""
    lines: list[str] = ["# 数据库 Schema（仅可使用以下表和字段）\n"]
    lines.append(
        "表关系：users(1)—(n)orders(1)—(n)order_items；"
        "products(1)—(n)order_items；categories(1)—(n)products；"
        "channels(1)—(n)orders；orders(1)—(n)payments；orders(1)—(n)refunds；"
        "channels(1)—(n)traffic_sessions；traffic_sessions(1)—(n)traffic_events；"
        "traffic_sessions.order_id 可关联 orders.id；ad_spend 按日期和渠道归集；"
        "products(1)—(n)inventory_snapshots（缺失快照的库存未知）；"
        "orders(1)—(0..1)shipments（没有记录表示履约状态未知）\n"
    )
    for table, columns in ALLOWED_TABLES.items():
        lines.append(f"表 {table}: {', '.join(columns)}")
    from app.database.executor import get_data_source

    source = get_data_source()
    if source.mode != "demo":
        catalog = source.get_schema()
        lines.append(f"已配置业务 schema：{source.schema}。允许使用表名或该 schema 限定的表名。")
        for table, columns in catalog.columns.items():
            lines.append(f"字段类型 {table}: " + ", ".join(f"{name} {kind}" for name, kind in columns.items()))
    return "\n".join(lines)


def get_allowed_tables() -> set[str]:
    """返回允许查询的表名集合。"""
    return set(ALLOWED_TABLES.keys())


def get_allowed_columns(table: str) -> set[str]:
    """返回指定表的允许字段集合（表不在白名单则返回空集）。"""
    return set(ALLOWED_TABLES.get(table, []))


@dataclass(frozen=True)
class SchemaCatalog:
    columns: dict[str, dict[str, str]]
    keys: dict[str, tuple[str, ...]]


_RELATIONS = text("""
    SELECT c.relname, a.attname, t.typname, pg_catalog.format_type(a.atttypid, a.atttypmod),
           pg_catalog.has_column_privilege(c.oid, a.attnum, 'SELECT')
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid
    JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
    WHERE n.nspname = :schema AND c.relkind IN ('r', 'p', 'v', 'm')
      AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY c.relname, a.attnum
""")
_KEYS = text("""
    SELECT c.relname, pg_catalog.pg_get_constraintdef(k.oid)
    FROM pg_catalog.pg_constraint k
    JOIN pg_catalog.pg_class c ON c.oid = k.conrelid
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_catalog.pg_class target ON target.oid = k.confrelid
    WHERE n.nspname = :schema AND c.relname IN :relations
      AND (k.contype = 'p' OR (k.contype = 'f' AND target.relnamespace = n.oid AND target.relname IN :relations))
    ORDER BY c.relname, k.conname
""").bindparams(bindparam("relations", expanding=True))
_ROLE = text("""
    SELECT EXISTS (
               SELECT 1 FROM pg_catalog.pg_roles r
               WHERE (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls
                      OR r.rolname IN ('pg_read_all_data', 'pg_write_all_data', 'pg_read_server_files',
                                      'pg_write_server_files', 'pg_execute_server_program'))
                 AND pg_has_role(r.oid, 'MEMBER')
           ),
           has_database_privilege(current_database(), 'CREATE'),
           has_database_privilege(current_database(), 'TEMP'),
           has_schema_privilege(:schema, 'USAGE'),
           EXISTS (
               SELECT 1 FROM pg_catalog.pg_namespace n
               WHERE left(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema'
                 AND has_schema_privilege(n.oid, 'CREATE')
           )
""")
# 检查外部账号实际可用的权限，包括 PUBLIC 与继承授权。
_EXTERNAL_PRIVILEGES = text("""
    SELECT c.relname, n.nspname,
           (has_table_privilege(c.oid, 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(c.oid, 'INSERT,UPDATE,REFERENCES,SELECT WITH GRANT OPTION')
                OR pg_has_role(c.relowner, 'MEMBER')) AS can_write,
           has_any_column_privilege(c.oid, 'SELECT') AS can_read
    FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f')
      AND left(n.nspname, 3) <> 'pg_' AND n.nspname <> 'information_schema'
      AND has_schema_privilege(n.oid, 'USAGE')
""")
_INT_TYPES = {"int2", "int4", "int8"}
_TEXT_TYPES = {"text", "varchar", "bpchar"}
_MONEY = {"price", "cost_price", "unit_price", "discount_amount", "paid_amount", "refund_amount", "amount"}
_TEXT = {"name", "status", "region", "brand", "warehouse", "event_type", "session_id"}
_TIMES = {"created_at", "order_time", "paid_at", "refund_time", "started_at", "occurred_at", "shipped_at", "delivered_at"}


def _field_types(table: str, column: str) -> set[str]:
    if column in _TEXT or (table, column) == ("traffic_sessions", "id"):
        return _TEXT_TYPES
    if column in _MONEY:
        return {"numeric"}
    if column in _TIMES:
        return {"timestamp"}
    if column.endswith("_date"):
        return {"date"}
    return _INT_TYPES


def inspect_catalog(conn: Connection, schema: str, *, external: bool) -> SchemaCatalog:
    """Inspect the canonical projection through the same account used for queries."""
    elevated, can_create_db_objects, can_temp, can_use_schema, can_create_schema_objects = conn.execute(
        _ROLE, {"schema": schema}
    ).one()
    if elevated or not can_use_schema or (external and (can_create_db_objects or can_temp or can_create_schema_objects)):
        raise ValueError("查询角色具有额外权限或缺少目标 schema 的 USAGE")
    if external:
        for name, namespace, can_write, can_read in conn.execute(_EXTERNAL_PRIVILEGES):
            if (can_write or can_read) and (
                can_write or namespace != schema or name not in ALLOWED_TABLES
            ):
                raise ValueError("查询角色具有业务投影以外的读取权限或具备写权限")

    actual = {}
    for table, column, base_type, display_type, can_read in conn.execute(_RELATIONS, {"schema": schema}):
        if table not in ALLOWED_TABLES:
            if not external:
                raise ValueError("演示 schema 中存在额外业务对象")
            continue
        if column not in ALLOWED_TABLES[table] or not can_read:
            raise ValueError(f"数据源字段或读取权限与契约不一致：{table}")
        if base_type not in _field_types(table, column):
            raise ValueError(f"数据源字段类型与契约不一致：{table}.{column}")
        actual.setdefault(table, {})[column] = display_type

    for table, fields in ALLOWED_TABLES.items():
        if set(actual.get(table, {})) != set(fields):
            raise ValueError(f"数据源缺少约定的业务表或字段：{table}")
    keys = {}
    for table, definition in conn.execute(_KEYS, {"schema": schema, "relations": tuple(ALLOWED_TABLES)}):
        keys.setdefault(table, []).append(definition)
    return SchemaCatalog(actual, {table: tuple(definitions) for table, definitions in keys.items()})


def verify_schema() -> tuple[bool, str]:
    """Fail startup on privilege, projection or connection mismatches."""
    from app.database.executor import get_data_source

    try:
        get_data_source().get_schema(refresh=True)
    except ValueError as exc:
        return False, str(exc)
    except SQLAlchemyError:
        return False, "无法验证数据源连接或 Schema"
    return True, ""
