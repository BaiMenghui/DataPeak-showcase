"""LangGraph 子图定义 Data Query Skill 的查询、校验与只读执行边界。"""
from typing import Literal
import time

from langgraph.graph import END, START, StateGraph

from app.agent.nodes import execute_sql, generate_sql, load_context, plan_query, validate_sql
from app.agent.state import AgentState
from app.agent.trace import trace_node


def _start_query(state: AgentState) -> AgentState:
    started = time.perf_counter()
    trace_node(state["trace"], state["request_id"], "data_query_skill", started)
    return plan_query(state)


def _validate_route(state: AgentState) -> Literal["execute_sql", "reject", "retry"]:
    """安全校验后的条件路由：通过则执行，否则拒绝。"""
    if state["comparison_shape_error"]:
        return "retry"
    return "execute_sql" if state.get("sql_valid") else "reject"


def _execute_route(state: AgentState) -> Literal["done", "retry"]:
    """执行后的条件路由：成功则分析，失败则进入重试判断。"""
    # 若执行节点留下了错误（errors 中最后一条来自 executor），则失败
    errors = state.get("errors", [])
    if errors and errors[-1].get("node") == "executor":
        return "retry"
    return "done"


def _retry_route(state: AgentState) -> Literal["generate_sql", "error"]:
    """重试判断：未超上限且错误可修复则回 SQL 生成，否则最终错误。

    权限不足、超时、连接失败等错误不可重试（P1-6）。
    """
    retry_count = state.get("retry_count", 0)
    retryable = state.get("retryable_error", True)
    if retry_count == 1 and retryable:  # 重试节点进入时已经递增计数
        return "generate_sql"
    return "error"


def _reject_response(state: AgentState) -> AgentState:
    """拒绝响应节点：安全校验未通过时，返回可理解错误。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")
    state["answer"] = f"查询被安全策略拒绝：{state.get('rejection_reason', '')}"
    state["final_error"] = True
    trace_node(
        state["trace"], request_id, "reject",
        start, status="rejected",
        summary=state.get("rejection_reason", ""),
    )
    return state


def _error_response(state: AgentState) -> AgentState:
    """错误响应节点：执行失败且重试耗尽时，返回明确错误。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")
    state["answer"] = state["answer"] or "查询失败，请稍后重试或检查数据。"
    state["final_error"] = True
    trace_node(
        state["trace"], request_id, "error",
        start, status="error", summary="重试耗尽，返回错误",
    )
    return state


def _retry_step(state: AgentState) -> AgentState:
    """重试节点：递增重试计数，清空执行错误。"""
    state["retry_count"] = state.get("retry_count", 0) + 1
    # 清空执行阶段的错误，准备重新生成 SQL
    state["errors"] = [e for e in state.get("errors", []) if e.get("node") != "executor"]
    return state


def build_data_query_skill():
    """接受已就绪的 AgentState，返回查询结果或拒绝、失败状态。"""
    graph = StateGraph(AgentState)
    graph.add_node("plan_query", _start_query)
    graph.add_node("load_context", load_context)
    graph.add_node("generate_sql", generate_sql)
    graph.add_node("validate_sql", validate_sql)
    graph.add_node("execute_sql", execute_sql)
    graph.add_node("reject", _reject_response)
    graph.add_node("retry", _retry_step)
    graph.add_node("error", _error_response)
    graph.add_edge(START, "plan_query")
    graph.add_edge("plan_query", "load_context")
    graph.add_edge("load_context", "generate_sql")
    graph.add_edge("generate_sql", "validate_sql")
    graph.add_conditional_edges("validate_sql", _validate_route)
    graph.add_conditional_edges("execute_sql", _execute_route, {"done": END, "retry": "retry"})
    graph.add_conditional_edges("retry", _retry_route)
    graph.add_edge("reject", END)
    graph.add_edge("error", END)
    return graph.compile()
