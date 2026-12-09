"""Data Analysis Skill: analyze validated query output without accessing the database or model."""
from __future__ import annotations

import re
import time

from langgraph.graph import END, START, StateGraph

from app.agent.business_analysis import comparison_for, contribution_for
from app.agent.customer_analysis import aggregate_customer_results
from app.agent.operations_analysis import aggregate_operations
from app.agent.state import AgentState
from app.agent.trace import trace_node
from app.agent.traffic_analysis import aggregate_traffic

_AGGREGATORS = {
    "operations_catalog": (aggregate_operations, "operations_summary"),
    "traffic_catalog": (aggregate_traffic, "traffic_summary"),
    "customer_catalog": (aggregate_customer_results, "customer_summary"),
}


def _aggregate_query_inputs(state: AgentState) -> None:
    inputs = state.get("analysis_inputs")
    if not inputs:
        return
    state["analysis_inputs"] = {}
    aggregate, summary_key = _AGGREGATORS[state["query_plan"]["source"]]
    data = inputs["purchases"] if summary_key == "customer_summary" else inputs
    result, summary = aggregate(state["intent"], data)
    state[summary_key] = summary
    state["query_result"] = result.rows
    state["query_columns"] = result.columns


def analyze_data(state: AgentState) -> AgentState:
    """数据分析节点：用 Pandas 整理查询结果，计算汇总统计。

    只做确定性计算，不虚构数据；空结果时明确标记。
    """
    start = time.perf_counter()
    request_id = state.get("request_id", "")

    try:
        _aggregate_query_inputs(state)
    except Exception as exc:
        state["final_error"] = True
        state["answer"] = "查询结果分析失败，请稍后重试。"
        state["errors"].append({
            "node": "data_analysis_skill", "error_type": type(exc).__name__, "message": "分析输入处理失败",
        })
        trace_node(state["trace"], request_id, "analyzer", start, status="error",
                   error_type=type(exc).__name__, summary="业务数据聚合失败")
        return state
    rows = state.get("query_result", [])
    columns = state.get("query_columns", [])

    # 判断是否"伪空结果"：聚合查询（如 SUM）对空结果集返回单行 NULL，
    # 这类结果没有业务意义，应视为空数据（手册：没有数据就明确说明）。
    def _effectively_empty(rows: list[Any]) -> bool:
        if not rows:
            return True
        if len(rows) == 1 and all(v is None for v in rows[0]):
            return True
        return False

    is_empty = _effectively_empty(rows)

    analysis: dict[str, Any] = {
        "row_count": len(rows),
        "columns": columns,
        "is_empty": is_empty,
        "summary": None,
    }

    if state.get("operations_summary"):
        analysis["operations"] = state["operations_summary"]
    elif state.get("traffic_summary"):
        analysis["traffic"] = state["traffic_summary"]
    elif state.get("customer_summary"):
        analysis["customer"] = state["customer_summary"]
    elif not is_empty and rows and columns:
        try:
            import pandas as pd

            df = pd.DataFrame(rows, columns=columns)
            # 数值列做基础统计（Decimal 等类型用 to_numeric 转换后识别）
            summary: dict[str, Any] = {}
            for col in columns:
                numeric = pd.to_numeric(df[col], errors="coerce")
                # 整列都能转数值（无 NaN 由类型转换引入）才视为数值列
                if numeric.notna().all() and not numeric.empty:
                    summary[col] = {
                        "sum": float(numeric.sum()),
                        "mean": float(numeric.mean()),
                    }
            if summary:
                analysis["summary"] = summary
            analysis["row_count"] = len(df)

            # 排名与贡献度（P2-1）：≥2 列且第一列为维度、第二列为数值时，
            # 计算每个维度的值、占比（贡献度）并降序排名。数字由 Pandas 确定性计算。
            if len(columns) >= 2:
                dim_col, val_col = columns[0], columns[1]
                val_numeric = pd.to_numeric(df[val_col], errors="coerce")
                if val_numeric.notna().all():
                    total = float(val_numeric.sum())
                    if total and total > 0:
                        ranking = [
                            {
                                "dimension": str(r[dim_col]),
                                "value": float(r[val_col]),
                                "share": round(float(r[val_col]) / total * 100, 2),
                            }
                            for _, r in df.iterrows()
                        ]
                        ranking.sort(key=lambda x: x["value"], reverse=True)
                        analysis["ranking"] = ranking
                        analysis["top1"] = ranking[0]

            # 增长率与环比（P2-1）：第一列为日期（时间序列）时，
            # 先按时间升序排序（P1-3 修复，避免 SQL 未排序导致首末值错误），
            # 再计算首末增长率 + 相邻环比。数字由 Pandas 确定性计算。
            if len(columns) >= 2:
                dim_col, val_col = columns[0], columns[1]
                if len(df) >= 2:
                    first_label = str(df.iloc[0][dim_col])
                    if re.search(r"\d{4}[-/]\d{1,2}", first_label):
                        val_numeric = pd.to_numeric(df[val_col], errors="coerce")
                        if val_numeric.notna().all():
                            # P1-3：标准化日期并按时间升序排序，再取首末值
                            time_col = pd.to_datetime(df[dim_col], errors="coerce")
                            ordered = val_numeric.loc[time_col.sort_values().index].reset_index(drop=True)
                            first = float(ordered.iloc[0])
                            last = float(ordered.iloc[-1])
                            growth_rate = (
                                round((last - first) / first * 100, 2) if first else None
                            )
                            changes = []
                            for i in range(1, len(ordered)):
                                prev = float(ordered.iloc[i - 1])
                                cur = float(ordered.iloc[i])
                                if prev:
                                    changes.append(round((cur - prev) / prev * 100, 2))
                            analysis["trend"] = {
                                "is_time_series": True,
                                "growth_rate": growth_rate,      # 首末增长率（%）
                                "period_over_period": changes,   # 相邻环比（%）
                            }
        except Exception as exc:
            analysis["error"] = type(exc).__name__

    task = state["intent"]
    source = state["query_plan"].get("source")
    truncated = state.get("query_truncated", False)
    contribution = contribution_for(task, columns, rows) if source == "catalog" and not truncated else None
    comparison = comparison_for(task, columns, rows, zero_missing=bool(contribution))
    if comparison:
        analysis["comparison"] = comparison
        analysis["summary"] = None
        analysis.pop("ranking", None)
        analysis.pop("top1", None)
    if contribution:
        analysis["contribution"] = contribution
    if truncated and task.get("comparison_time_range"):
        analysis["comparison_truncated"] = True
    state["analysis"] = analysis
    trace_node(
        state["trace"], request_id, "analyzer",
        start,
        summary="空结果" if analysis["is_empty"] else f"分析 {analysis['row_count']} 行",
    )
    return state


def _start_analysis(state: AgentState) -> AgentState:
    trace_node(state["trace"], state["request_id"], "data_analysis_skill", time.perf_counter())
    return analyze_data(state)


def build_data_analysis_skill():
    """Run analysis only after Data Query Skill has executed successfully."""
    graph = StateGraph(AgentState)
    graph.add_node("analyze_data", _start_analysis)
    graph.add_edge(START, "analyze_data")
    graph.add_edge("analyze_data", END)
    return graph.compile()
