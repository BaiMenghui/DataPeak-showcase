"""只读执行器安全机制测试（阶段 3 措施 7 补测 + P0-4 只读事务）。

验证：
- 行数截断：超过 max_rows 时截断并标记 truncated。
- 超时：慢查询被 statement_timeout 中断（抛 OperationalError）。
- 只读事务：写操作被 READ ONLY 事务拒绝（纵深防御）。

注意：这些测试直接针对 ReadonlyExecutor，绕过 SQLGuard。
需要数据库容器已启动且样例数据已导入。
"""
import pytest
from sqlalchemy.exc import OperationalError

from app.database.executor import ReadonlyExecutor


def _make_executor(max_rows=None, timeout_ms=None):
    ex = ReadonlyExecutor()
    if max_rows is not None:
        ex._max_rows = max_rows
    if timeout_ms is not None:
        ex._timeout_ms = timeout_ms
    return ex


def test_row_truncation():
    """超过 max_rows 时截断并标记 truncated=True。"""
    ex = _make_executor(max_rows=3)
    result = ex.execute("SELECT id, name FROM users ORDER BY id")
    assert result.truncated is True
    assert result.row_count == 3
    assert len(result.rows) == 3


def test_row_not_truncated_when_under_limit():
    """未超过 max_rows 时不截断。"""
    ex = _make_executor(max_rows=1000)
    result = ex.execute("SELECT id, name FROM users ORDER BY id")
    assert result.truncated is False
    # users 表 500 行（扩充后演示集），应全部返回
    assert result.row_count == 500


def test_statement_timeout_raises():
    """慢查询（pg_sleep）被 statement_timeout 中断，抛出 OperationalError。"""
    ex = _make_executor(timeout_ms=1000)
    with pytest.raises(OperationalError):
        ex.execute("SELECT pg_sleep(10)")


def test_columns_and_rows_shape():
    """返回结果包含列名与行数据，结构正确。"""
    ex = _make_executor()
    result = ex.execute("SELECT id, name FROM users ORDER BY id LIMIT 2")
    assert result.columns == ["id", "name"]
    assert result.row_count == 2
    assert isinstance(result.rows[0], list)


def test_readonly_transaction_blocks_write():
    """P0-4：只读事务应拦截写操作（绕过 SQLGuard 直接执行也写不进去）。"""
    ex = _make_executor()
    with pytest.raises(Exception):
        ex.execute("INSERT INTO users (name, region) VALUES ('test', '华东')")
    with pytest.raises(Exception):
        ex.execute("DELETE FROM users")
