"""Select and validate a ChartSpec for a successful analysis or a chart-only follow-up."""
from __future__ import annotations

import time

from langgraph.graph import END, START, StateGraph

from app.agent.chart_spec import available_chart_types, build_chart_spec, validate_chart_spec
from app.agent.state import AgentState
from app.agent.trace import trace_node


def visualize(state: AgentState) -> AgentState:
    """Consume result rows and analysis. Preserve the table when charting is unavailable."""
    start = time.perf_counter()
    trace = state["trace"]
    request = state["request_id"]
    if state["chart_reused"]:
        chart = state["previous_chart"]
        kind = state["chart_type"]
        if kind in available_chart_types(chart):
            state["chart_config"] = {**chart, "chart_type": kind, "type": kind}
            state["answer"] = "已用上一轮查询结果重新绘图。"
            trace_node(trace, request, "reuse_chart", start)
        else:
            state["chart_reused"] = False
            state["clarification_needed"] = True
            state["answer"] = "请选择上轮结果支持的图表类型。"
        trace_node(trace, request, "visualization_skill", start, summary="复用已有图表数据")
        return state

    columns, rows = state["query_columns"], state["query_result"]
    try:
        if state["analysis"].get("is_empty") and state["query_plan"].get("source") != "operations_catalog":
            spec = {"chart_type": "none", "reason": "无数据"}
        elif len(set(columns)) != len(columns) or any(len(row) != len(columns) for row in rows):
            spec = {"chart_type": "none", "reason": "结果字段与数据无法唯一对应，可查看结果表。"}
        else:
            spec = build_chart_spec(state, columns, rows)
        if not validate_chart_spec(spec):
            spec = {"chart_type": "none", "reason": "结果没有足够的可绘制数据，可查看结果表。"}
        state["chart_config"] = spec
        trace_node(trace, request, "visualization_skill", start, summary=spec["chart_type"])
    except Exception as exc:
        state["chart_config"] = {"chart_type": "none", "reason": "图表暂无法生成，可查看结果表。"}
        trace_node(trace, request, "visualization_skill", start, status="error",
                   error_type=type(exc).__name__, summary="已保留结果表")
    return state


def build_visualization_skill():
    """Register chart selection in LangGraph, separate from fetching and analysis."""
    graph = StateGraph(AgentState)
    graph.add_node("visualize", visualize)
    graph.add_edge(START, "visualize")
    graph.add_edge("visualize", END)
    return graph.compile()
