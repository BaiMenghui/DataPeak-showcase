"""应用配置：从 .env 读取环境变量。

原则：密钥不硬编码，统一通过 pydantic-settings 从环境变量/.env 加载。
"""
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field
from sqlalchemy.engine import URL

from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_project_root() -> Path:
    """定位项目根目录（本地与 Docker 容器通用，不依赖固定 parent 层数）。

    本地结构：D:\\DataPeak\\backend\\app\\core\\config.py → 根 = D:\\DataPeak
    容器结构：/app/app/core/config.py → 根 = /app（Dockerfile 复制了 docs/scripts）
    两者相差一层 backend/，故不用固定 parent 计数，而是：
    1. 优先环境变量 PROJECT_ROOT；
    2. 向上查找包含 docs/ 目录的祖先目录（本地与容器都有 docs/）。
    """
    env_root = os.environ.get("PROJECT_ROOT")
    if env_root:
        return Path(env_root).resolve()
    current = Path(__file__).resolve().parent
    for parent in (current, *current.parents):
        if (parent / "docs").is_dir():
            return parent
    # 兜底：向上 4 级（兼容旧逻辑）
    return Path(__file__).resolve().parent.parent.parent.parent


# 项目根目录（config.py 位于 backend/app/core/）
PROJECT_ROOT = _find_project_root()


class Settings(BaseSettings):
    """全局配置。字段名与环境变量一一对应（大小写不敏感）。"""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 应用
    app_name: str = "DataPeak"
    app_version: str = "0.3.0"
    release_revision: str = Field(default="", max_length=64, pattern=r"^[a-zA-Z0-9._-]*$")
    backend_port: int = 8000
    # 运行环境：development / production（生产环境启用配置严格校验）
    environment: str = "development"
    public_demo: bool = False
    public_demo_origin: str = ""
    public_demo_signing_key: str = Field(default="", repr=False)
    public_demo_per_session_per_minute: int = Field(default=18, ge=1, le=120)
    public_demo_requests_per_minute: int = Field(default=180, ge=1, le=1000)
    public_demo_concurrency: int = Field(default=6, ge=1, le=20)
    account_db_path: Path | None = None
    login_required: bool = False
    admin_mfa_required: bool = False
    admin_mfa_key: str = Field(default="", repr=False)
    public_model_enabled: bool = False

    # PostgreSQL（开发库，管理员账号用于阶段 2 骨架；只读账号阶段 3 启用）
    postgres_user: str = "datapeak"
    postgres_password: str = "datapeak_dev_password"
    postgres_db: str = "datapeak"
    db_host: str = "localhost"
    db_port: int = Field(default=5433, ge=1, le=65535)
    db_connect_timeout_seconds: int = Field(default=5, ge=1, le=60)

    # A process has one deployment-configured source.
    data_source_mode: Literal["demo", "staging", "production"] = "demo"
    data_source_schema: str = "public"
    data_source_sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"
    data_source_sslrootcert: str = ""

    # 只读账号（Agent 查询用，阶段 3 创建）
    db_readonly_user: str = "datapeak_reader"
    db_readonly_password: str = "datapeak_reader_dev_password"

    # 大模型 API
    llm_api_key: str = Field(default="replace_me", repr=False)
    llm_base_url: str = "https://example.invalid/v1"
    llm_model: str = "your-model-name"

    # 模型调用约束
    llm_timeout_seconds: float = 30.0
    llm_max_retries: int = 2
    public_model_max_tokens: int = Field(default=1200, ge=256, le=4096)

    # SQL 安全约束（阶段 3，手册第 6 章）
    db_statement_timeout_ms: int = Field(default=5000, ge=1)      # statement_timeout 5 秒
    db_max_return_rows: int = Field(default=1000, ge=1)           # 最大返回行数

    @property
    def readonly_database_url(self) -> URL:
        """Build a typed URL, preserving punctuation in secrets and identifiers."""
        return URL.create(
            "postgresql+psycopg", username=self.db_readonly_user, password=self.db_readonly_password,
            host=self.db_host, port=self.db_port, database=self.postgres_db,
        )

    def validate_data_source(self) -> list[str]:
        problems = []
        schema = self.data_source_schema
        if not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", schema) or schema.startswith("pg_") or schema == "information_schema":
            problems.append("DATA_SOURCE_SCHEMA 必须是非系统的 PostgreSQL schema 名称")
        if self.data_source_mode == "demo" and schema != "public":
            problems.append("演示库使用 public schema")
        if self.environment.lower() == "production" and self.data_source_mode != "production":
            problems.append("生产环境需要 DATA_SOURCE_MODE=production")
        if self.data_source_mode != "demo" and (
            not self.db_readonly_user or self.db_readonly_user == self.postgres_user
            or self.db_readonly_password in ("", "replace_me", "password", "datapeak_reader_dev_password", "datapeak_dev_password")
        ):
            problems.append("外部数据源需要独立的只读账号和有效口令")
        if self.data_source_mode == "production" and self.data_source_sslmode != "verify-full":
            problems.append("生产数据源必须使用 DATA_SOURCE_SSLMODE=verify-full")
        return problems

    def validate_environment(self) -> list[str]:
        problems = self.validate_data_source()
        if self.admin_mfa_required:
            from cryptography.fernet import Fernet

            if not self.login_required or self.account_db_path is None:
                problems.append("后台双重验证需要账号和强制登录")
            try:
                Fernet(self.admin_mfa_key.encode("ascii"))
            except (ValueError, UnicodeError):
                problems.append("后台双重验证需要有效的 ADMIN_MFA_KEY")
        if self.public_model_enabled:
            if not self.public_demo or not self.login_required or self.account_db_path is None:
                problems.append("公网模型功能需要 HTTPS、强制登录和账号数据库")
            problems.extend(self._model_configuration_problems())
            try:
                endpoint = urlsplit(self.llm_base_url)
                if (endpoint.scheme != "https" or not endpoint.hostname
                        or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment):
                    problems.append("公网模型服务需要有效的 HTTPS 地址")
            except ValueError:
                problems.append("公网模型服务需要有效的 HTTPS 地址")
        if self.login_required and (not self.public_demo or self.account_db_path is None):
            problems.append("登录专用入口需要 HTTPS 演示配置和账号数据库")
        if self.account_db_path is not None and not self.public_demo:
            problems.append("测试账号功能仅在 HTTPS 演示环境启用")
        if self.public_demo:
            try:
                origin = urlsplit(self.public_demo_origin)
                origin_valid = (origin.scheme == "https" and bool(origin.hostname)
                                and not (origin.path or origin.query or origin.fragment or origin.username or origin.password))
                _ = origin.port
            except ValueError:
                origin_valid = False
            if not origin_valid:
                problems.append("公网演示需要配置 HTTPS 站点原点")
            if len(self.public_demo_signing_key) < 32:
                problems.append("匿名会话需要独立的高熵签名密钥，长度至少 32 个字符")
            if self.data_source_mode != "demo" or self.postgres_db != "datapeak_public_demo":
                problems.append("公网演示必须使用独立的 datapeak_public_demo 数据库")
            if (len(self.postgres_password) < 16 or len(self.db_readonly_password) < 16
                    or self.postgres_password == self.db_readonly_password
                    or self.postgres_password == "datapeak_dev_password"
                    or self.db_readonly_password == "datapeak_reader_dev_password"):
                problems.append("公网演示需要两个独立的随机数据库口令")
            return problems
        if self.environment.lower() != "production" and self.data_source_mode != "production":
            return problems
        return [*problems, *self._model_configuration_problems()]

    def _model_configuration_problems(self) -> list[str]:
        problems = []
        if self.llm_api_key in ("", "replace_me", "your-api-key"):
            problems.append("llm_api_key 仍为占位值")
        if "example.invalid" in self.llm_base_url:
            problems.append("llm_base_url 仍为示例地址")
        if self.llm_model in ("", "your-model-name"):
            problems.append("llm_model 仍为占位值")
        return problems


@lru_cache
def get_settings() -> Settings:
    """返回单例配置对象（进程内缓存，避免重复读取）。"""
    return Settings()
