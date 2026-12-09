from types import SimpleNamespace

from app.agent.nodes import _classify_db_error
from app.core.config import Settings
from app.database.executor import ReadonlyExecutor


def test_production_source_requires_tls_and_hides_password_in_url():
    password = "fixture-only-strong-credential@+/!"
    settings = Settings(data_source_mode="production", data_source_schema="analytics",
                        data_source_sslmode="require", db_readonly_password=password)
    assert any("verify-full" in item for item in settings.validate_data_source())
    ready = settings.model_copy(update={"data_source_sslmode": "verify-full"})
    assert ready.validate_data_source() == []
    assert ready.readonly_database_url.password == password
    assert password not in str(ready.readonly_database_url)


def test_invalid_schema_rejected_before_creating_pool():
    settings = Settings(data_source_mode="staging", data_source_schema="pg_catalog",
                        db_readonly_password="fixture-only-strong-credential")
    try:
        ReadonlyExecutor(settings)
    except ValueError as exc:
        assert "DATA_SOURCE_SCHEMA" in str(exc)
    else:
        raise AssertionError("System schemas must not be enabled for business queries")


def test_database_error_classification_keeps_server_message_private():
    class ServerError(Exception):
        def __init__(self, sqlstate):
            self.orig = SimpleNamespace(sqlstate=sqlstate)
            super().__init__("Fixture private connection details")

    expected = {
        "42501": ("权限不足：只读账号无法执行该操作", False),
        "57014": ("查询超时，请缩小查询范围", False),
        "08006": ("数据库连接失败", False),
        "42703": ("查询字段、分组或 SQL 语法不符合业务 Schema", True),
    }
    for sqlstate, safe_response in expected.items():
        assert _classify_db_error(ServerError(sqlstate)) == safe_response
