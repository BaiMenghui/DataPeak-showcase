"""Compose an auditable business report from existing query, chart and insight results."""
from __future__ import annotations

from decimal import Decimal
import json
import time
from typing import Any

from langgraph.graph import END, START, StateGraph

from app.agent.customer_analysis import describe_customer_result
from app.agent.metric_catalog import DAILY_METRICS, DAILY_REPORT, METRICS, PERIOD_REPORT
from app.agent.operations_analysis import describe_operations
from app.agent.state import AgentState
from app.agent.trace import accumulate_usage, trace_node
from app.agent.traffic_analysis import describe_traffic
from app.database.executor import get_data_source
from app.llm.client import get_llm_client


# 报告生成系统提示词（阶段 6）：数字必须来自查询结果，模型只解释不编造
REPORT_SYSTEM_PROMPT = """你是数据分析报告撰写助手。根据给定的查询结果和统计摘要，生成简洁、有数据依据的分析报告。

## 严格规则
1. 只能引用下面给出的具体数字，禁止编造、估算或自行计算任何新数字。
2. conclusion 是事实结论，必须直接引用已有数字。
3. insights 是基于数据的推断，用"可能""值得关注"等措辞，不得冒充事实。
4. recommendations 是行动建议。
5. limitations 说明数据范围或指标口径的局限。
6. 只输出一个 JSON 对象，格式固定为：
   {"conclusion": "一句话结论", "insights": ["发现1", "发现2"], "recommendations": ["建议1"], "limitations": ["限制说明"]}
   不要输出 JSON 之外的内容，不要使用 Markdown 代码块。
"""


def _generate_report(
    question: str, columns: list[str], rows: list[Any], analysis: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """调用 LLM 生成结构化报告（结论/发现/建议，区分事实/推断/建议）。

    数字全部来自查询结果和分析摘要，模型只负责解释，不自行计算。
    """
    client = get_llm_client()
    summary_text = json.dumps(analysis.get("summary"), ensure_ascii=False) if analysis.get("summary") else "无"
    ranking_text = json.dumps(analysis.get("ranking", []), ensure_ascii=False) if analysis.get("ranking") else "无"
    trend_text = json.dumps(analysis.get("trend"), ensure_ascii=False) if analysis.get("trend") else "无"

    user_content = (
        f"## 查询问题\n{question}\n\n"
        f"## 列名\n{columns}\n\n"
        f"## 查询结果（前 20 行）\n{str(rows[:20])}\n\n"
        f"## 统计摘要（程序已计算，直接引用）\n{summary_text}\n\n"
        f"## 排名与贡献度\n{ranking_text}\n\n"
        f"## 增长率与环比（时间序列时）\n{trend_text}\n"
    )
    result = client.chat(
        [
            {"role": "system", "content": REPORT_SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
        ],
        json_mode=True,
    )
    data = result.get("json")
    if not isinstance(data, dict) or not isinstance(data.get("conclusion"), str):
        raise ValueError("报告缺少可用的结论")
    report = {"conclusion": data["conclusion"].strip()}
    if not report["conclusion"]:
        raise ValueError("报告结论为空")
    for field in ("insights", "recommendations", "limitations"):
        values = data.get(field, [])
        if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
            raise ValueError("报告段落格式错误")
        report[field] = [item.strip() for item in values if item.strip()]
    return report, result.get("usage")


def _describe_comparison(state: AgentState) -> None:
    task = state["intent"]
    analysis = state["analysis"]
    contribution = analysis.get("contribution")
    metric = METRICS.get(task.get("metric_id"))
    business_insight = state["business_insight"]
    limitations = list(business_insight.get("limitations", []))
    insights = [fact["text"] for fact in business_insight.get("facts", [])]
    if contribution:
        current = Decimal(contribution["current_total"])
        prior = Decimal(contribution["comparison_total"])
        change = Decimal(contribution["change"])
        rate = contribution["change_rate"]
        rate_label = f"{Decimal(rate):+,.2f}%" if rate is not None else "无可比基数"
        state["answer"] = (
            f"{contribution['current_period']} GMV 为 {current:,.2f} 元，"
            f"{contribution['comparison_period']}为 {prior:,.2f} 元。"
            f"变化额 {change:+,.2f} 元，变化率 {rate_label}。"
        )
    else:
        label = metric.label if metric else "指标"
        state["answer"] = (
            f"已查询{task['time_range']}与{task['comparison_time_range']}的{label}，"
            f"共返回 {analysis['row_count']} 组结果。"
        )
    pairs = [pair for series in analysis["comparison"] for pair in series["rows"]]
    if any(pair["change"] is None for pair in pairs):
        limitations.append("缺少任一期数据的分组保留空值，无法计算变化额和变化率。")
    if any(pair["change"] is not None and pair["change_rate"] is None for pair in pairs):
        limitations.append("对比期为 0 的分组可以计算变化额，变化率无可比基数。")
    if analysis.get("comparison_truncated"):
        limitations.append("结果达到返回行数上限，仅计算已返回分组的变化。")
    elif task.get("analysis_kind") == "contribution" and not contribution:
        limitations.append("渠道贡献拆解需要完整的渠道分组和两期有效数据。")
    state["report"] = {"conclusion": state["answer"], "insights": insights, "limitations": limitations}


def compose_report_narrative(state: AgentState) -> AgentState:
    """响应生成节点：基于数据生成有依据的结论（事实与推断分开）。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")

    analysis = state.get("analysis", {})
    rows = state.get("query_result", [])

    if state["query_plan"].get("source") == "operations_catalog":
        state["answer"], limitations = describe_operations(state["intent"], state["operations_summary"], rows)
        state["report"] = {"conclusion": state["answer"], "limitations": limitations}
        trace_node(state["trace"], request_id, "answer", start, summary="按固定业务口径生成库存与履约答复")
        return state

    if analysis.get("is_empty"):
        state["answer"] = ("所选统计期内没有可用的已完成 7 天观察的流量数据。"
                           if state["intent"].get("traffic_metric") else "没有查询到符合条件的数据。")
        state["report"] = {}
        trace_node(state["trace"], request_id, "answer", start, summary="空结果")
        return state

    columns = state.get("query_columns", [])

    source = state["query_plan"].get("source")
    if source in (DAILY_REPORT, PERIOD_REPORT):
        values = dict(zip(columns, rows[0]))
        is_comparison = source == PERIOD_REPORT
        metrics = []
        for key in DAILY_METRICS:
            metric = METRICS[key]
            digits = 0 if key == "orders" else 2
            value = Decimal(str(values[f"{key}_current" if is_comparison else key]))
            metrics.append(f"{metric.label} {value:,.{digits}f} {metric.unit}")
        limitations = [
            "订单量和 GMV 按下单日期统计，支付和退款按各自发生日期统计。当天退款可能来自更早的订单。",
            "没有符合指标口径的记录时，该指标显示为 0。",
        ]
        if is_comparison:
            task = state["intent"]
            title = "经营周报" if task["time_range"] == "本周" else "经营月报"
            if values["report_date"] == values["report_end"]:
                state["answer"] = f"{task['time_range']}{title}暂未累计完整自然日。"
            else:
                state["answer"] = (
                    f"{title}已汇总 {values['report_date']} 至 {values['report_end']}（不含）。"
                    f"本期{'，'.join(metrics)}。"
                )
            limitations.append("两期按相同数量的已结束自然日统计，统计结束日不计入。")
            if any(pair["change_rate"] is None for metric in analysis.get("comparison", []) for pair in metric["rows"]):
                limitations.append("对比期数值为 0 时，变化率显示为无可比基数。")
        elif "report_end" in values:
            state["answer"] = f"经营汇总覆盖 {values['report_date']} 至 {values['report_end']}（不含）。{'，'.join(metrics)}。"
            limitations.append("汇总使用已结束的自然日。")
        else:
            state["answer"] = f"{values['report_date']} 经营日报：{'，'.join(metrics)}。"
        if state["intent"]["time_range"] == "今天":
            limitations.append("今天尚未结束，数值以本次查询时库内已记录的数据为准。")
        state["report"] = {"conclusion": state["answer"], "limitations": limitations}
        trace_node(state["trace"], request_id, "answer", start, summary="按固定指标生成经营汇报")
        return state

    if state["query_plan"].get("source") == "traffic_catalog":
        state["answer"], limitations = describe_traffic(state["intent"], state["traffic_summary"])
        insight = state["business_insight"]
        facts = [fact["text"] for fact in insight.get("facts", [])]
        state["answer"] += "".join(facts)
        state["report"] = {
            "conclusion": state["answer"], "insights": facts,
            "limitations": [*limitations, *insight.get("limitations", [])],
        }
        trace_node(state["trace"], request_id, "answer", start, summary="根据已核对的会话和归因金额生成答复")
        return state

    if state["query_plan"].get("source") == "customer_catalog":
        state["answer"], limitations = describe_customer_result(state["intent"], state["customer_summary"], rows)
        state["report"] = {"conclusion": state["answer"], "limitations": limitations}
        trace_node(state["trace"], request_id, "answer", start, summary="使用固定业务口径生成用户经营答复")
        return state

    if analysis.get("comparison"):
        _describe_comparison(state)
        trace_node(state["trace"], request_id, "answer", start, summary="已根据两期结果生成变化说明")
        return state

    if state["query_plan"].get("source") == "catalog":
        task = state["intent"]
        metric = METRICS[task["metric_id"]]
        period = task["time_range"]
        limitations = []
        if len(rows) == 1 and columns == ["metric_value"]:
            digits = 0 if metric.unit in ("笔", "件") else 2
            state["answer"] = f"{period}{metric.label}为 {Decimal(str(rows[0][0])):,.{digits}f} {metric.unit}。"
        elif task.get("analysis_kind") == "ranking":
            state["answer"] = f"{period}{metric.label}排名已返回 {len(rows)} 项，第一名是{rows[0][0]}。"
            if task["metric_id"] == "refund_amount" and task["dimensions"] == ["商品"]:
                limitations.append("明细退款直接计入对应商品。整单退款按折后明细金额分摊，折后合计为零时按明细均摊。")
        else:
            comparison = task.get("comparison_time_range")
            periods = f"{period}与{comparison}" if comparison else period
            state["answer"] = f"已查询{periods}的{metric.label}，共 {len(rows)} 组结果。"
        state["report"] = {"conclusion": state["answer"], "limitations": limitations}
        trace_node(state["trace"], request_id, "answer", start, summary="根据指标目录和结果生成答复")
        return state

    if get_data_source().mode != "demo":
        state["answer"] = f"查询成功，共返回 {len(rows)} 行数据。"
        state["report"] = {
            "conclusion": state["answer"],
            "limitations": ["外部数据源使用本地结果报告。"],
        }
        trace_node(state["trace"], request_id, "answer", start, summary="按外部数据源的本地报告规则返回")
        return state

    # 演示数据可生成原有模型解读。
    try:
        report, report_usage = _generate_report(
            state.get("user_question", ""), columns, rows, analysis
        )
        accumulate_usage(state, report_usage)
        state["report"] = {**report, "narrative_source": "model"}
        state["answer"] = report["conclusion"]
    except Exception as exc:
        # 报告生成失败不阻断查询结果返回，降级为简单回答
        state["answer"] = f"查询成功，共返回 {analysis.get('row_count', 0)} 行数据。"
        state["report"] = {
            "conclusion": state["answer"],
            "narrative_source": "fallback",
            "limitations": ["本次未生成模型解读，可通过结果表和图表核对数据。"],
        }
        state["errors"].append(
            {"node": "report", "error_type": type(exc).__name__, "message": "模型解读不可用"}
        )

    trace_node(state["trace"], request_id, "answer", start, summary="生成响应与报告")
    return state


def assemble_report(state: AgentState) -> AgentState:
    """Attach data scope, presentation metadata and the existing evidence to the narrative."""
    start = time.perf_counter()
    task = state["intent"]
    analysis = state["analysis"]
    narrative = state["report"]
    chart = state["chart_config"]
    window = analysis.get("traffic") or analysis.get("customer") or {}
    if task.get("analysis_kind") == DAILY_REPORT and "report_end" in state["query_columns"]:
        values = dict(zip(state["query_columns"], state["query_result"][0]))
        window = {"period_start": values["report_date"], "period_end_exclusive": values["report_end"]}
    limitations = list(narrative.get("limitations", []))
    if analysis.get("is_empty"):
        limitations.append("本次查询没有可用于分析的数据。")
    if state["query_truncated"] and not analysis.get("comparison_truncated"):
        limitations.append("结果达到返回行数上限，报告只覆盖已返回的数据。")
    source = narrative.get("narrative_source", "verified")
    if source == "model":
        limitations.append("模型解读基于查询结果预览和统计摘要，可用结果表核对数值。")
    state["report"] = {
        **narrative,
        "conclusion": narrative.get("conclusion") or state["answer"],
        "narrative_source": source,
        "status": "empty" if analysis.get("is_empty") else "ready",
        "scope": {
            "time_range": task.get("time_range", ""),
            "comparison_time_range": task.get("comparison_time_range", ""),
            "metrics": task.get("metrics", []),
            **{key: task[key] for key in ("warehouse", "product") if task.get(key)},
            "dimensions": task.get("dimensions", []),
            "filters": task.get("filters", []),
            **{key: window[key] for key in ("period_start", "period_end_exclusive", "observed_through")
               if window.get(key)},
        },
        "result": {
            "row_count": len(state["query_result"]),
            "chart_type": chart.get("chart_type", "none"),
            "chart_title": chart.get("title", ""),
            "chart_reason": chart.get("reason", ""),
        },
        "evidence": state["business_insight"].get("facts", []),
        "limitations": list(dict.fromkeys(limitations)),
    }
    trace_node(state["trace"], state["request_id"], "report_skill", start, summary="已组织业务分析报告")
    return state


def build_report_skill():
    graph = StateGraph(AgentState)
    graph.add_node("compose_narrative", compose_report_narrative)
    graph.add_node("assemble_report", assemble_report)
    graph.add_edge(START, "compose_narrative")
    graph.add_edge("compose_narrative", "assemble_report")
    graph.add_edge("assemble_report", END)
    return graph.compile()
