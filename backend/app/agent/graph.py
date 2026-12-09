"""LangGraph 请求分流与数据分析工作流。

依据手册第 4.1 节节点流程图，用 StateGraph 串联节点并实现：
- 条件路由：区分数据任务、对话响应和追问；处理 SQL 校验或执行失败。
- 有限重试：执行失败可回退到 SQL 生成重试一次。
- 异常分支：校验失败/重试耗尽 → 错误响应。

启动：START → Agent Router → 查询理解 Skill → 查询规划 → Schema/指标读取 → 生成 SQL
     → 安全校验 →（通过）执行 →（成功）分析 → 响应 → END
                 →（拒绝）→ 拒绝响应 → END
        执行失败 → 有限重试 →（可重试）回生成 SQL /（不可重试）错误响应 → END
"""
from __future__ import annotations

from typing import Any, Literal

from langgraph.graph import END, START, StateGraph

from app.agent.business_insight_skill import build_business_insight_skill
from app.agent.data_analysis_skill import build_data_analysis_skill
from app.agent.data_query_skill import build_data_query_skill
from app.agent.followup import BARE_METRIC, NEW_TOPIC
from app.agent.metric_catalog import compact_question, resolve_daily_report
from app.agent.metric_help_skill import build_metric_help_skill
from app.agent.nodes import identify_intent
from app.agent.query_understanding_skill import understand_query
from app.agent.report_skill import build_report_skill
from app.agent.router import INTENT_ANSWERS
from app.agent.session import SessionStore, build_result_preview, get_session_store
from app.agent.state import AgentState, new_state
from app.agent.trace import trace_node
from app.agent.visualization_skill import build_visualization_skill
from app.database.executor import get_data_source
import time


def _route_intent(state: AgentState) -> Literal["query_understanding_skill", "clarify", "respond_to_intent", "visualization_skill", "metric_help_skill"]:
    """只有通过校验的数据查询意图才进入数据工作流。"""
    if state["chart_reused"]:
        return "visualization_skill"
    if state["help_topic"]:
        return "metric_help_skill"
    intent_type = state.get("intent_type")
    if intent_type == "data_query":
        return "query_understanding_skill"
    if intent_type is None:
        return "clarify"
    return "respond_to_intent"


def _clarify_or_plan(state: AgentState) -> Literal["data_query_skill", "clarify"]:
    """将数据任务送往查询规划或追问。"""
    return "clarify" if state["clarification_needed"] else "data_query_skill"


def _clarify_response(state: AgentState) -> AgentState:
    """追问响应节点：信息不完整时，返回追问问题。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")
    state["clarification_needed"] = True
    state["answer"] = (
        state.get("clarification_question") or "请补充要查看的指标或时间范围。"
    )
    trace_node(
        state["trace"], request_id, "clarify",
        start, status="clarification",
        summary="请求用户补充信息",
    )
    return state


def _respond_to_intent(state: AgentState) -> AgentState:
    """用代码维护的答复处理非数据意图。"""
    start = time.perf_counter()
    intent_type = state["intent_type"]
    if intent_type == "meta" and not state["answer"] and get_data_source().mode != "demo":
        state["answer"] = (
            "我是 DataPeak，使用当前部署配置的 PostgreSQL 只读业务数据源。"
            "可查询的业务字段由授权投影确定，实际数据范围以查询结果为准。"
        )
    state["answer"] = state["answer"] or INTENT_ANSWERS[intent_type]
    rejected = intent_type == "safety"
    if rejected:
        state["final_error"] = True
        state["rejection_reason"] = "请求超出了只读数据分析权限"
    trace_node(
        state["trace"], state["request_id"], "respond_to_intent", start,
        status="rejected" if rejected else "ok", summary=f"intent_type={intent_type}",
    )
    return state


def build_graph():
    """构建 LangGraph 工作流。"""
    graph = StateGraph(AgentState)

    # 注册节点
    graph.add_node("identify_intent", identify_intent)
    graph.add_node("query_understanding_skill", understand_query)
    graph.add_node("respond_to_intent", _respond_to_intent)
    graph.add_node("metric_help_skill", build_metric_help_skill())
    graph.add_node("data_query_skill", build_data_query_skill())
    graph.add_node("data_analysis_skill", build_data_analysis_skill())
    graph.add_node("visualization_skill", build_visualization_skill())
    graph.add_node("business_insight_skill", build_business_insight_skill())
    graph.add_node("report_skill", build_report_skill())
    graph.add_node("clarify", _clarify_response)

    # 边与条件路由
    graph.add_edge(START, "identify_intent")
    graph.add_conditional_edges("identify_intent", _route_intent)
    graph.add_conditional_edges(
        "query_understanding_skill", _clarify_or_plan,
    )
    graph.add_edge("clarify", END)
    graph.add_edge("respond_to_intent", END)
    graph.add_edge("metric_help_skill", END)

    graph.add_conditional_edges(
        "data_query_skill",
        lambda state: "failed" if state["final_error"] else "analysis",
        {"failed": END, "analysis": "data_analysis_skill"},
    )

    graph.add_conditional_edges(
        "data_analysis_skill",
        lambda state: "failed" if state["final_error"] else "respond",
        {"failed": END, "respond": "visualization_skill"},
    )
    graph.add_conditional_edges(
        "visualization_skill",
        lambda state: "done" if state["chart_reused"] or state["clarification_needed"] else "respond",
        {"done": END, "respond": "business_insight_skill"},
    )
    graph.add_edge("business_insight_skill", "report_skill")
    graph.add_edge("report_skill", END)

    return graph.compile()


# 单例（进程内复用，编译开销只在首次）
_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def run_agent(
    question: str,
    request_id: str,
    session_id: str = "",
) -> dict[str, Any]:
    """执行 Agent 工作流，返回最终状态（供 API 层调用）。

    支持多轮上下文：若提供 session_id，则读取该会话历史注入工作流，
    并在本轮结束后把结果写入历史。

    Args:
        question: 用户问题。
        request_id: 请求唯一标识。
        session_id: 会话标识（多轮上下文用，空则视为无会话）。

    Returns:
        最终 state 字典（含 answer、trace、errors 等）。
    """
    store = get_session_store()
    new_topic = bool(NEW_TOPIC.match(question))
    history = store.get_history(session_id) if session_id and not new_topic else []
    result = run_with_history(question, request_id, session_id, history)
    record = history_record(question, result) if session_id else None
    if session_id and record:
        store.append(session_id, **record, replace_history=new_topic)
    elif session_id and new_topic:
        store.clear(session_id)
    return result


def run_with_history(
    question: str, request_id: str, session_id: str, history: list[dict[str, Any]],
) -> dict[str, Any]:
    """Run the graph against an already-authorized history snapshot."""
    if NEW_TOPIC.match(question):
        history = []
    history_context = SessionStore.format_context(history)
    previous = history[-1] if history else {}
    previous_task = previous.get("task", {})
    metric = BARE_METRIC.fullmatch(compact_question(question))
    if metric and not previous.get("complete"):
        # Recover the stated date in saved conversations where the old clarification lost it.
        period_turn = previous
        last_metric = BARE_METRIC.fullmatch(compact_question(previous.get("question", "")))
        if (
            len(history) >= 2 and last_metric and not previous_task.get("time_range")
            and last_metric["metric"].upper() == metric["metric"].upper()
        ):
            period_turn = history[-2]
        if not period_turn.get("complete"):
            previous_task = resolve_daily_report(period_turn.get("question", "")) or previous_task

    start = time.perf_counter()
    initial = new_state(question, request_id, session_id=session_id, history_context=history_context)
    initial["previous_task"] = previous_task
    initial["previous_task_complete"] = previous.get("complete", False)
    initial["previous_chart"] = previous.get("chart", {})
    graph = get_graph()
    result = graph.invoke(initial)
    result["total_duration_ms"] = round((time.perf_counter() - start) * 1000, 1)

    return result


def history_record(question: str, result: dict[str, Any]) -> dict[str, Any] | None:
    """Keep the same data-task context for anonymous and saved conversations."""
    save_task = (
        result.get("intent_type") == "data_query"
        and not result["chart_reused"]
        and not result["final_error"]
        and result["intent"]
    )
    if not save_task:
        return None
    return {
        "question": question,
        "sql": result["sql_draft"] if result["sql_valid"] else "",
        "result_preview": build_result_preview(result.get("query_result", [])) if get_data_source().mode == "demo" else [],
        "answer": result.get("answer", ""),
        "task": result["intent"],
        "chart": result["chart_config"],
        "complete": result["query_complete"],
    }
