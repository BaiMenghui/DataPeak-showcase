"""Extract business observations from the approved analysis and its result table."""
from __future__ import annotations

from decimal import Decimal
import time

from langgraph.graph import END, START, StateGraph

from app.agent.state import AgentState
from app.agent.trace import trace_node
from app.agent.traffic_metrics import STEPS

FUNNEL_SMALL_SAMPLE = 30


def _fact(text: str, metric: str, period: str, row_numbers: list[int], **values) -> dict:
    return {
        "text": text,
        "evidence": {"metric": metric, "period": period, "row_numbers": row_numbers, "values": values},
    }


def _gmv_insights(analysis: dict, columns: list, rows: list) -> dict:
    contribution = analysis.get("contribution")
    if not contribution or analysis.get("comparison_truncated"):
        return {}
    net = Decimal(contribution["change"])
    period = f"{contribution['current_period']}与{contribution['comparison_period']}"
    labels = {
        1: "主要增长拉动" if net > 0 else "主要抵消项" if net < 0 else "最大正向变化",
        -1: "主要抵消项" if net > 0 else "主要下降来源" if net < 0 else "最大负向变化",
    }
    dimension = columns.index("dimension")
    by_channel = {str(row[dimension]): position for position, row in enumerate(rows, 1)}
    facts = []
    for sign in (-1, 1) if net < 0 else (1, -1):
        candidates = [
            (item, Decimal(item["change"])) for item in contribution["items"]
            if Decimal(item["change"]) * sign > 0
        ]
        if not candidates:
            continue
        selected, change = max(candidates, key=lambda candidate: abs(candidate[1]))
        tied = [item["name"] for item, value in candidates if value == change]
        tie_note = f"等 {len(tied)} 个渠道并列" if len(tied) > 1 else ""
        name = selected["name"]
        facts.append(_fact(
            f"{labels[sign]}为{name}{tie_note}，GMV 变化额 {change:+,.2f} 元。",
            "gmv_change", period, [by_channel[channel] for channel in tied],
            channel=name, current=selected["current"], comparison=selected["comparison"],
            change=selected["change"], net_change=contribution["change"],
        ))
    return {"facts": facts, "limitations": ["渠道贡献是两期金额差值。经营原因需要结合额外证据验证。"]}


def _funnel_insights(task: dict, summary: dict, columns: list, rows: list) -> dict:
    if not summary or not rows:
        return {}

    start, end = task["start_step"], task["end_step"]
    period = f"{summary['period_start']} 至 {summary['period_end_exclusive']}（不含）"
    limits = ["查询时点尚未覆盖完整统计期，仅使用已完成观察的会话。"] if summary.get("cut_short") else []
    channel_mode = bool(task["dimensions"])
    if channel_mode:
        start_column = columns.index(("visit", "view", "cart", "paid")[start])
        end_column = columns.index(("visit", "view", "cart", "paid")[end])
        name_index, rate_index = columns.index("channel"), columns.index("drop")
        candidates = [
            (row[name_index], row[start_column], row[end_column], row[rate_index], [i])
            for i, row in enumerate(rows, 1) if row[rate_index] is not None and row[start_column] > row[end_column]
        ]
    else:
        step, count = columns.index("step"), columns.index("sessions")
        rate_index = columns.index("drop_rate")
        by_step = {row[step]: (i, row) for i, row in enumerate(rows, 1)}
        candidates = []
        for before, after in zip(STEPS[start:end], STEPS[start + 1:end + 1]):
            left_number, left = by_step[before]
            right_number, right = by_step[after]
            if right[rate_index] is not None and left[count] > right[count]:
                candidates.append((
                    f"{before}到{after}", left[count], right[count], right[rate_index], [left_number, right_number],
                ))
    if not candidates:
        return {"facts": [], "limitations": limits}

    def rank(candidate):
        _, before, after, rate, _ = candidate
        return rate if channel_mode else before - after

    selected = max(candidates, key=rank)
    name, before, after, rate, row_numbers = selected
    tied_count = sum(rank(item) == rank(selected) for item in candidates)
    tie_note = f"（{tied_count} 项并列）" if tied_count > 1 else ""
    if channel_mode:
        headline = f"{name}从{STEPS[start]}到{STEPS[end]}的流失率最高{tie_note}"
    else:
        headline = f"按流失会话数，{name}流失最多{tie_note}"
    fact = _fact(
        f"{headline}，流失 {before - after:,} 个会话，流失率 {rate:.2f}%。",
        "funnel_drop", period, row_numbers,
        group=name, start_sessions=before, end_sessions=after, lost_sessions=before - after, drop_rate=str(rate),
    )
    if before < FUNNEL_SMALL_SAMPLE:
        limits.append(f"该项以 {before} 个会话为分母，少于 {FUNNEL_SMALL_SAMPLE}，流失率仅供参考。")
    return {"facts": [fact], "limitations": limits}


def derive_business_insight(state: AgentState) -> AgentState:
    """Produce evidence-linked facts for supported results without another model or database call."""
    start = time.perf_counter()
    task, analysis = state["intent"], state["analysis"]
    columns, rows = state["query_columns"], state["query_result"]
    try:
        if task.get("analysis_kind") == "contribution":
            state["business_insight"] = _gmv_insights(analysis, columns, rows)
        elif task.get("traffic_metric") == "funnel":
            state["business_insight"] = _funnel_insights(task, analysis.get("traffic", {}), columns, rows)
        trace_node(
            state["trace"], state["request_id"], "business_insight_skill", start,
            summary=f"生成 {len(state['business_insight'].get('facts', []))} 条可核查洞察",
        )
    except (ValueError, KeyError, IndexError, ArithmeticError, TypeError) as exc:
        state["business_insight"] = {}
        trace_node(state["trace"], state["request_id"], "business_insight_skill", start, status="error",
                   error_type=type(exc).__name__, summary="洞察所需字段不可用")
    return state


def build_business_insight_skill():
    graph = StateGraph(AgentState)
    graph.add_node("derive_insight", derive_business_insight)
    graph.add_edge(START, "derive_insight")
    graph.add_edge("derive_insight", END)
    return graph.compile()
