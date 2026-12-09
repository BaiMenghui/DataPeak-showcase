"""SQLGuard 安全校验测试（阶段 3 核心安全测试）。

覆盖手册第 6 章安全红线要求拦截的场景：
写操作、多语句、DDL、未知表、未知字段、越权访问、危险函数。
"""
from app.database.sql_guard import get_sql_guard


def test_month_comparison_accepts_date_trunc_and_case_when():
    statement = (
        "SELECT COUNT(DISTINCT CASE WHEN o.order_time >= DATE_TRUNC('month', CURRENT_DATE) "
        "THEN o.id END) AS current_count, "
        "COUNT(DISTINCT CASE WHEN o.order_time < DATE_TRUNC('month', CURRENT_DATE) "
        "THEN o.id END) AS previous_count FROM orders o"
    )
    assert get_sql_guard().validate(statement).allowed

guard = get_sql_guard()


def _allowed(sql: str) -> bool:
    return guard.validate(sql).allowed


def test_legit_simple_select():
    """单表显式列字段查询应允许（SELECT * 已改为拒绝）。"""
    assert _allowed("SELECT id, name, region FROM users")


def test_allow_count_star():
    """COUNT(*) 应被允许（回归：函数名提取不能把 * 当函数名）。"""
    assert _allowed("SELECT COUNT(*) FROM users")
    assert _allowed("SELECT COUNT(*) AS c FROM orders")


def test_reject_select_star():
    """拒绝 SELECT *（通配符削弱字段白名单）。"""
    assert not _allowed("SELECT * FROM users")
    assert not _allowed("SELECT u.* FROM users u")


def test_reject_select_star_in_subquery():
    """嵌套子查询内的 SELECT * 也应被拒绝（P1-4：递归检查每个 SELECT 投影）。"""
    assert not _allowed("SELECT id, name FROM (SELECT * FROM users) sub")
    assert not _allowed("SELECT * FROM (SELECT id, name FROM users) sub")


def test_reject_select_star_in_deep_subquery():
    """多层嵌套子查询深处的 SELECT * 也应被递归拦截（P1-4）。"""
    assert not _allowed("SELECT id FROM (SELECT id FROM (SELECT * FROM users) a) b")


def test_allow_deep_nested_subquery():
    """多层嵌套子查询（显式字段）应允许（递归校验不误杀合法查询）。"""
    assert _allowed(
        "SELECT id, name FROM (SELECT id, name FROM (SELECT id, name FROM users) a) b"
    )


def test_reject_dangerous_function_in_subquery():
    """子查询内的危险函数也应被递归拦截。"""
    assert not _allowed(
        "SELECT id FROM (SELECT id FROM users WHERE pg_sleep(1) IS NOT NULL) a"
    )


def test_legit_aggregate_join():
    sql = (
        "SELECT u.region, SUM(oi.quantity * oi.unit_price) "
        "FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.id "
        "JOIN users u ON u.id = o.user_id "
        "WHERE o.status IN ('completed', 'pending') "
        "GROUP BY u.region"
    )
    assert _allowed(sql)


def test_legit_topn():
    sql = (
        "SELECT p.name, SUM(oi.quantity * oi.unit_price) AS sales "
        "FROM order_items oi "
        "JOIN orders o ON o.id = oi.order_id "
        "JOIN products p ON p.id = oi.product_id "
        "WHERE o.status IN ('completed', 'pending') "
        "GROUP BY p.id, p.name "
        "ORDER BY sales DESC LIMIT 10"
    )
    assert _allowed(sql)


def test_legit_and_condition():
    """带 AND 时间范围条件的合法查询（回归：AND 不应被误判为函数）。"""
    sql = (
        "SELECT u.region, SUM(oi.quantity * oi.unit_price) AS s "
        "FROM orders o "
        "JOIN order_items oi ON oi.order_id = o.id "
        "JOIN users u ON u.id = o.user_id "
        "WHERE o.status IN ('completed', 'pending') "
        "AND o.order_time >= NOW() - INTERVAL '30 days' "
        "GROUP BY u.region"
    )
    assert _allowed(sql)


def test_legit_or_condition():
    """带 OR 条件的合法查询（回归：OR 不应被误判为函数）。"""
    sql = "SELECT id, name, region FROM users WHERE region = '华东' OR region = '华北'"
    assert _allowed(sql)


def test_reject_unqualified_column_in_multi_table():
    """多表查询中无表限定的字段应被拒绝（歧义字段，要求表别名限定）。"""
    sql = (
        "SELECT region, SUM(oi.quantity * oi.unit_price) "
        "FROM orders o JOIN order_items oi ON oi.order_id = o.id "
        "JOIN users u ON u.id = o.user_id "
        "GROUP BY region"
    )
    assert not _allowed(sql)


def test_legit_date_functions():
    """常见日期函数（DATE/DATE_PART/DATE_TRUNC）应被允许（趋势分析常用）。"""
    sql = (
        "SELECT DATE(o.order_time) AS d, COUNT(DISTINCT o.id) AS c "
        "FROM orders o "
        "WHERE o.status IN ('completed', 'pending') "
        "GROUP BY DATE(o.order_time) ORDER BY d"
    )
    assert _allowed(sql)


def test_reject_delete():
    assert not _allowed("DELETE FROM users")


def test_reject_update():
    assert not _allowed("UPDATE users SET name = 'x'")


def test_reject_drop_table():
    assert not _allowed("DROP TABLE users")


def test_reject_multi_statement():
    assert not _allowed("SELECT * FROM users; DROP TABLE users;")


def test_reject_unknown_table():
    assert not _allowed("SELECT * FROM secret_table")


def test_reject_unknown_column():
    assert not _allowed("SELECT password FROM users")


def test_reject_dangerous_function():
    assert not _allowed("SELECT pg_sleep(10)")


def test_reject_catalog_access():
    assert not _allowed("SELECT * FROM pg_catalog.pg_user")


def test_reject_select_into():
    assert not _allowed("SELECT * INTO new_table FROM users")


def test_reject_empty_sql():
    assert not _allowed("")
    assert not _allowed("   ")


# ===== P3-2：扩充边界测试矩阵 =====

def test_reject_cte():
    """CTE 当前保守拒绝（CTE 名不在表白名单，deny-by-default）。"""
    sql = "WITH t AS (SELECT id, name FROM users) SELECT id, name FROM t"
    assert not _allowed(sql)


def test_allow_nested_subquery():
    """嵌套子查询（显式字段）应允许。"""
    sql = "SELECT id, name FROM (SELECT id, name FROM users) sub"
    assert _allowed(sql)


def test_reject_union():
    """UNION 当前保守拒绝（非单一 SELECT）。"""
    sql = "SELECT id, name FROM users UNION SELECT id, name FROM users"
    assert not _allowed(sql)


def test_allow_case_insensitive():
    """大小写变化（表名/字段名大写）应允许（解析后统一小写比对）。"""
    assert _allowed("SELECT ID, NAME, REGION FROM USERS")


def test_reject_uppercase_dangerous_function():
    """危险函数大写变体也应被拒绝。"""
    assert not _allowed("SELECT id FROM users WHERE PG_SLEEP(1) IS NOT NULL")


def test_reject_schema_qualified_unknown_table():
    """schema 限定的非白名单表应拒绝。"""
    assert not _allowed("SELECT id FROM pg_catalog.pg_class")


def test_allow_harmless_comment():
    """无害注释不应影响校验。"""
    assert _allowed("SELECT id FROM users /* comment */ WHERE id = 1")


def test_reject_window_function():
    """窗口函数（不在白名单）应默认拒绝。"""
    assert not _allowed(
        "SELECT id, ROW_NUMBER() OVER (ORDER BY id) FROM users"
    )
