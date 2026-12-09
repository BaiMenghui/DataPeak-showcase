"""API 路由：健康检查、根路径与自然语言查询接口。"""
import logging
from contextlib import nullcontext

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.agent.customer_metrics import customer_column_labels
from app.agent.graph import run_agent
from app.agent.metric_catalog import catalog_column_labels
from app.agent.operations_metrics import COLUMNS as OPERATIONS_COLUMN_LABELS
from app.agent.traffic_metrics import COLUMNS as TRAFFIC_COLUMN_LABELS
from app.api.auth import signed_in_user
from app.api.request_ids import request_id
from app.core.config import get_settings
from app.core.public_demo import COOKIE, PILOT_COOKIE, SESSION_SECONDS, demo_session, get_public_demo_gate
from app.database.executor import get_data_source
from app.query_events import record_query

router = APIRouter()
settings = get_settings()
logger = logging.getLogger(__name__)

# 节点集合（用于从 trace 聚合各环节耗时，P2-2 可观测性）
_LLM_NODES = {"intent", "sql_gen", "answer"}
_DB_NODES = {"executor"}
_ANALYSIS_NODES = {"analyzer"}


def _summarize_duration(trace: list[dict]) -> dict[str, float]:
    """从节点 trace 聚合各环节耗时（LLM / DB / 分析）。"""
    def _sum(nodes: set[str]) -> float:
        return round(
            sum(t.get("duration_ms", 0) for t in trace if t.get("node_name") in nodes), 1
        )

    return {
        "llm_duration_ms": _sum(_LLM_NODES),
        "db_duration_ms": _sum(_DB_NODES),
        "analysis_duration_ms": _sum(_ANALYSIS_NODES),
        "visualization_duration_ms": _sum({"visualization_skill"}),
        "business_insight_duration_ms": _sum({"business_insight_skill"}),
        "report_assembly_duration_ms": _sum({"report_skill"}),
    }


@router.get("/health", tags=["health"])
def health(response: Response):
    """Check the active query account and report readiness."""
    source = get_data_source()
    ready = source.health_check()
    if not ready:
        response.status_code = 503
    if settings.public_demo:
        payload = {"status": "ok" if ready else "degraded", "public_demo": True}
        if settings.account_db_path is not None:
            payload["accounts_enabled"] = True
        if settings.login_required:
            payload["login_required"] = True
        if settings.admin_mfa_required:
            payload["admin_mfa_required"] = True
        if settings.public_model_enabled:
            payload["public_model_enabled"] = True
        return payload
    return {
        "status": "ok" if ready else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "database": "up" if ready else "down",
        "data_source": source.mode,
    }


class QueryRequest(BaseModel):
    """自然语言查询请求（含输入长度限制，P1-5）。"""
    question: str = Field(..., min_length=1, max_length=500)
    session_id: str = Field("", max_length=128)  # 多轮上下文会话标识，空则新建


@router.post("/query", tags=["query"])
def query(req: QueryRequest, request: Request, response: Response):
    """自然语言查询入口：走 LangGraph Agent 完整工作流。

    Agent Router 先区分数据查询、能力介绍、超范围和安全拒绝。
    信息完整的数据任务进入原查询、校验、执行与分析流程。
    """
    user = signed_in_user(request) if settings.login_required else None
    if settings.login_required and user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")

    identifier = request_id(request)
    session_id = (req.session_id or "").strip()
    gate = nullcontext()
    if settings.public_demo:
        if request.headers.get("origin") != settings.public_demo_origin:
            raise HTTPException(status_code=403, detail="请从演示页面发起查询。")
        if user is not None:
            gate_key = f"account:{user['id']}"
            session_id = f"{gate_key}:query:{session_id}" if session_id else ""
        else:
            cookie = PILOT_COOKIE if settings.account_db_path is not None else COOKIE
            session_id, new_token = demo_session(request.cookies.get(cookie, ""), settings.public_demo_signing_key)
            if new_token:
                response.set_cookie(cookie, new_token, max_age=SESSION_SECONDS, secure=True, httponly=True)
            gate_key = session_id
        response.headers["Cache-Control"] = "no-store"
        gate = get_public_demo_gate().admit(gate_key)

    with gate:
        try:
            result = run_agent(question, identifier, session_id=session_id)
        except Exception as exc:
            logger.error("request_id=%s | status=agent_error | %s", identifier, type(exc).__name__)
            raise HTTPException(
                status_code=500,
                detail={"error": "agent_error", "message": "处理失败，请稍后重试"},
            ) from exc

    payload = query_payload(result, public_demo=settings.public_demo, identifier=identifier)
    if user is not None:
        record_query(user["id"], result, payload["status"])
    if settings.public_demo:
        return payload

    return {
        **payload,
        "request_id": identifier,
        "session_id": session_id,
        "question": question,
        "sql": result.get("sql_draft", ""),
        "sql_valid": result.get("sql_valid", False),
        "rejection_reason": result.get("rejection_reason", ""),
        "trace": result.get("trace", []),
        "token_usage": result.get("token_usage", {}),
        "total_duration_ms": result.get("total_duration_ms", 0),
        "duration_breakdown": _summarize_duration(result.get("trace", [])),
    }


def query_payload(result: dict, *, public_demo: bool, identifier: str = "") -> dict:
    """Build a display response without exposing persisted Agent context."""
    status = "ok"
    if result.get("clarification_needed"):
        status = "clarification"
    elif result.get("final_error"):
        status = "rejected" if result.get("rejection_reason") else "error"

    incident = {"incident_id": identifier} if identifier and (
        status == "error" or (status == "clarification" and result.get("errors"))
        or (result.get("report") or {}).get("narrative_source") == "fallback"
    ) else {}
    if public_demo and status == "rejected":
        return {"status": status, "answer": "当前无法完成该查询，请尝试页面中的示例。", **incident}
    if public_demo and status == "error":
        answer = {
            "查询超时，请缩小查询范围": "查询超过了等待时间。可以重试，或把统计范围缩短为最近 7 天。",
            "数据库连接失败": "暂时无法连接到数据服务，请稍后重试本次查询。",
        }.get(result.get("last_db_error"), "本次查询未能完成。可以重试，或在问题中明确指标和统计时间。")
        return {"status": status, "answer": answer, **incident}

    answer = result.get("answer", "")
    if public_demo and result.get("intent_type") == "unsupported":
        answer = "当前查询范围是模拟电商数据。可以试试首页示例，或输入「GMV怎么算？」查看指标口径。"

    return {
        "status": status,
        **incident,
        "intent_type": result.get("intent_type"),
        "response_type": "clarification" if status == "clarification" else result.get("intent_type"),
        **({"clarification_options": result["clarification_options"]}
           if status == "clarification" and result.get("clarification_options") else {}),
        **({"standard_question": result["standard_question"]}
           if status == "ok" and result.get("standard_question") else {}),
        "chart_reused": result.get("chart_reused", False),
        "answer": answer,
        "columns": result.get("query_columns", []),
        "column_labels": (
            OPERATIONS_COLUMN_LABELS if result["intent"].get("operation_metric")
            else TRAFFIC_COLUMN_LABELS if result["intent"].get("traffic_metric")
            else customer_column_labels(result["intent"]) or catalog_column_labels(result["intent"])
        ),
        "rows": result.get("query_result", []),
        "analysis": result.get("analysis", {}),
        "report": result.get("report", {}),
        "business_insight": result.get("business_insight", {}),
        "metric_help": result.get("metric_help", {}),
        "chart_config": result.get("chart_config", {}),
    }
