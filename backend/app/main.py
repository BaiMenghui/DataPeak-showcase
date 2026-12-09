"""DataPeak 后端入口（阶段 2）。

启动方式：
    cd backend
    .venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.accounts import AccountStore
from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.conversations import router as conversations_router
from app.api.feedback import router as feedback_router
from app.api.request_ids import attach_request_id
from app.api.routes import router
from app.core.config import get_settings
from app.core.logging_config import setup_logging
from app.database.executor import get_data_source
from app.database.schema import verify_schema

settings = get_settings()
logger = logging.getLogger(__name__)

# 统一日志配置（手册第 6 章措施 9：日志脱敏）
setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动门禁：配置校验（P3-4）+ schema 校验（P0-6）。"""
    # 配置校验：生产环境拒绝占位 Key/默认密码
    problems = settings.validate_environment()
    if problems:
        for p in problems:
            logger.error("配置校验失败：%s", p)
        raise RuntimeError(f"配置校验失败：{'; '.join(problems)}")

    # Schema 校验：数据库结构与白名单不一致时拒绝启动
    ok, msg = verify_schema()
    if not ok:
        logger.error("Schema 校验失败，拒绝启动：%s", msg)
        raise RuntimeError(f"数据库 schema 与白名单不一致：{msg}")
    logger.info("Schema 校验通过")
    try:
        if settings.account_db_path:
            AccountStore(settings.account_db_path).initialize()
        yield
    finally:
        get_data_source().close()


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="面向企业经营分析的自然语言数据分析助手（企业级智能数据分析 Agent）",
    lifespan=lifespan,
    docs_url=None if settings.public_demo else "/docs",
    redoc_url=None if settings.public_demo else "/redoc",
    openapi_url=None if settings.public_demo else "/openapi.json",
)
app.middleware("http")(attach_request_id)

# CORS：允许前端开发服务器（Vite 默认 5173）跨域调用
if not settings.public_demo:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )

# 挂载路由（当前仅 /health）
app.include_router(router)
app.include_router(auth_router)
app.include_router(conversations_router)
app.include_router(feedback_router)
app.include_router(admin_router)


@app.get("/", tags=["root"])
def root():
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "health": "/health",
    }
