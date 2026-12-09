"""Answer curated metric and schema questions without querying PostgreSQL."""
from __future__ import annotations

import time

from langgraph.graph import END, START, StateGraph

from app.agent.metric_help_catalog import HELP_ENTRIES, HelpEntry
from app.agent.state import AgentState
from app.agent.trace import trace_node
from app.database.executor import get_data_source


def explain_metric(state: AgentState) -> AgentState:
    start = time.perf_counter()
    entry = HELP_ENTRIES[state["help_topic"]]
    if state["help_topic"] == "coverage" and get_data_source().mode != "demo":
        entry = HelpEntry("当前数据源覆盖", (
            ("业务主题", "当前部署读取 PostgreSQL 数据源中已授权的业务表或视图。"),
            ("时间范围", "具体记录和日期范围取决于所接数据源，可通过统计查询核对。"),
        ), entry.example)
    state["metric_help"] = {
        "title": entry.title,
        "sections": [{"title": title, "text": text} for title, text in entry.sections],
        "example": entry.example,
    }
    state["answer"] = "\n".join([entry.title, *(text for _, text in entry.sections), f"可以接着问「{entry.example}」"])
    trace_node(state["trace"], state["request_id"], "metric_help_skill", start, summary=state["help_topic"])
    return state


def build_metric_help_skill():
    graph = StateGraph(AgentState)
    graph.add_node("explain_metric", explain_metric)
    graph.add_edge(START, "explain_metric")
    graph.add_edge("explain_metric", END)
    return graph.compile()
