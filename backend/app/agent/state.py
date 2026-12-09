"""LangGraph 的请求路由、数据查询与响应状态。"""
from __future__ import annotations

from typing import Any, TypedDict

from app.agent.router import IntentType
from app.database.executor import QueryResult


class AgentState(TypedDict, total=False):
    """Agent 工作流状态。

    使用 total=False 使节点可以按需更新字段。
    """
    # 请求标识
    request_id: str
    # 会话标识（多轮上下文）
    session_id: str
    # 历史对话上下文（供意图识别/SQL 生成理解指代）
    history_context: str
    previous_task: dict[str, Any]
    previous_task_complete: bool
    previous_chart: dict[str, Any]
    resolved_followup: bool
    chart_reused: bool
    customer_summary: dict[str, Any]
    traffic_summary: dict[str, Any]
    operations_summary: dict[str, Any]
    # 用户原始问题
    user_question: str
    help_topic: str
    metric_help: dict[str, Any]
    # 已通过校验的路由类型，无法判定时保持为空。
    intent_type: IntentType | None
    query_complete: bool
    # 结构化的数据任务，包括目标、指标、维度、时间和筛选条件。
    intent: dict[str, Any]
    # 是否需要追问
    clarification_needed: bool
    # 追问问题（clarification_needed=True 时填充）
    clarification_question: str
    clarification_options: list[str]
    standard_question: str
    model_query: dict[str, Any]
    # 查询计划
    query_plan: dict[str, Any]
    # 可用表字段（Schema 上下文）
    schema_context: dict[str, Any]
    # 指标口径（指标字典上下文）
    metric_context: dict[str, Any]
    # SQL 草案
    sql_draft: str
    # SQL 安全校验结果
    sql_valid: bool
    comparison_shape_error: bool
    # 拒绝原因
    rejection_reason: str
    # 查询结果（数据库原始行）
    query_result: list[Any]
    # 查询结果列名
    query_columns: list[str]
    query_truncated: bool
    analysis_inputs: dict[str, QueryResult]
    # 统计分析结果
    analysis: dict[str, Any]
    business_insight: dict[str, Any]
    # 图表配置
    chart_config: dict[str, Any]
    # 智能推荐的图表类型（意图识别输出，bar/line/pie）
    chart_type: str
    # 最终回复
    answer: str
    # 分析报告（结论/发现/建议，区分事实/推断/建议）
    report: dict[str, Any]
    # 错误记录
    errors: list[dict[str, Any]]
    # 节点执行记录（追踪）
    trace: list[dict[str, Any]]
    # 重试计数（SQL 生成/执行的有限重试）
    retry_count: int
    # 是否最终错误（不再重试）
    final_error: bool
    # 上次数据库错误（脱敏后，供 SQL 修复重试用）
    last_db_error: str
    # 当前错误是否可重试（权限/超时等不可重试）
    retryable_error: bool
    # LLM Token 累计（可观测性 P2-2：prompt/completion/total）
    token_usage: dict[str, int]
    # 端到端总耗时（毫秒）
    total_duration_ms: float


def new_state(question: str, request_id: str, session_id: str = "", history_context: str = "") -> AgentState:
    """构造初始状态。"""
    return AgentState(
        request_id=request_id,
        session_id=session_id,
        history_context=history_context,
        previous_task={},
        previous_task_complete=False,
        previous_chart={},
        resolved_followup=False,
        chart_reused=False,
        customer_summary={},
        traffic_summary={},
        operations_summary={},
        user_question=question,
        intent_type=None,
        help_topic="",
        metric_help={},
        query_complete=False,
        intent={},
        clarification_needed=False,
        clarification_question="",
        clarification_options=[],
        standard_question="",
        model_query={},
        query_plan={},
        schema_context={},
        metric_context={},
        sql_draft="",
        sql_valid=False,
        comparison_shape_error=False,
        rejection_reason="",
        query_result=[],
        query_columns=[],
        query_truncated=False,
        analysis_inputs={},
        analysis={},
        business_insight={},
        chart_config={},
        chart_type="",
        answer="",
        report={},
        errors=[],
        trace=[],
        retry_count=0,
        final_error=False,
        last_db_error="",
        retryable_error=True,
        token_usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        total_duration_ms=0.0,
    )
