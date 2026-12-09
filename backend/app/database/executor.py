"""PostgreSQL data-source adapter used by the Agent and the application lifecycle."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
import time
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings, get_settings
from app.database.schema import SchemaCatalog, inspect_catalog


@dataclass
class QueryResult:
    """Common result shared by query, analysis and visualization."""
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    data_source: str = ""
    duration_ms: float = 0.0


class ReadonlyExecutor:
    """Use one approved PostgreSQL schema per process and a dedicated read-only role."""

    def __init__(self, settings: Settings | None = None) -> None:
        settings = settings or get_settings()
        if problems := settings.validate_data_source():
            raise ValueError("；".join(problems))

        self.mode = settings.data_source_mode
        self.schema = settings.data_source_schema
        self._timeout_ms = settings.db_statement_timeout_ms
        self._max_rows = settings.db_max_return_rows
        options = (
            f"-c search_path=pg_catalog,{self.schema},pg_temp "
            f"-c default_transaction_read_only=on -c statement_timeout={self._timeout_ms}"
        )
        connect_args = {
            "options": options, "connect_timeout": settings.db_connect_timeout_seconds,
            "sslmode": settings.data_source_sslmode,
        }
        if settings.data_source_sslrootcert:
            connect_args["sslrootcert"] = settings.data_source_sslrootcert
        self._engine: Engine = create_engine(
            settings.readonly_database_url, connect_args=connect_args, pool_pre_ping=True, hide_parameters=True,
        )
        self._catalog: SchemaCatalog | None = None

    def get_schema(self, *, refresh: bool = False) -> SchemaCatalog:
        if self._catalog is None or refresh:
            with self._engine.connect() as conn:
                self._catalog = inspect_catalog(conn, self.schema, external=self.mode != "demo")
        return self._catalog

    def health_check(self) -> bool:
        try:
            with self._engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False

    def close(self) -> None:
        self._engine.dispose()
        self._catalog = None

    def execute(
        self, sql: str, *, params: dict[str, Any] | None = None, aggregation_input_limit: int | None = None,
    ) -> QueryResult:
        """Execute already validated SQL with bounded result fetching."""
        limit = self._max_rows if aggregation_input_limit is None else aggregation_input_limit
        with self._engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {self._timeout_ms}"))
            return self._read(conn, sql, limit, params=params)

    def execute_aggregation_inputs(self, statements: dict[str, str], *, limit: int) -> dict[str, QueryResult]:
        """Read the inputs in a single consistent PostgreSQL snapshot."""
        with self._engine.begin() as conn:
            conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            conn.execute(text(f"SET LOCAL statement_timeout = {self._timeout_ms}"))
            return {name: self._read(conn, statement, limit) for name, statement in statements.items()}

    def _read(self, conn, sql: str, limit: int, *, params: dict[str, Any] | None = None) -> QueryResult:
        start = time.perf_counter()
        with conn.execution_options(stream_results=True).execute(text(sql), params or {}) as result:
            columns = list(result.keys())
            rows = [list(row) for row in result.fetchmany(limit + 1)]
        truncated = len(rows) > limit
        rows = rows[:limit]
        return QueryResult(
            columns=columns, rows=rows, row_count=len(rows), truncated=truncated,
            data_source=self.mode, duration_ms=round((time.perf_counter() - start) * 1000, 2),
        )


@lru_cache
def get_data_source() -> ReadonlyExecutor:
    return ReadonlyExecutor()


def get_readonly_executor() -> ReadonlyExecutor:
    """Compatibility entry point for the existing query workflow."""
    return get_data_source()
