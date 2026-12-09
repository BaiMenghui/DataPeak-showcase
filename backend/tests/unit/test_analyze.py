"""数据分析节点与报告生成测试（阶段 6）。

覆盖手册阶段 6 验收标准中可确定性验证的部分：
- 排名与贡献度计算正确（数字可追溯）。
- 空数据不虚构（is_empty 判定正确）。
- 报告字段结构完整。
"""
from decimal import Decimal

from app.agent.data_analysis_skill import analyze_data
from app.agent.state import new_state


def _run_analyze(rows, columns):
    state = new_state("测试", "req-1")
    state["query_result"] = rows
    state["query_columns"] = columns
    return analyze_data(state)


def test_ranking_and_share_calculated():
    """分组查询结果应计算降序排名和贡献度占比。"""
    rows = [
        ["华北", Decimal("798.00")],
        ["华东", Decimal("616.00")],
        ["华南", Decimal("424.00")],
    ]
    state = _run_analyze(rows, ["region", "sales_amount"])

    ranking = state["analysis"]["ranking"]
    assert ranking, "应生成排名"
    # 降序
    assert ranking[0]["dimension"] == "华北"
    assert ranking[0]["value"] == 798.0
    # 贡献度：798 / (798+616+424=1838) ≈ 43.42%
    assert abs(ranking[0]["share"] - 43.42) < 0.1
    # top1 正确
    assert state["analysis"]["top1"]["dimension"] == "华北"


def test_empty_result_not_fabricated():
    """空结果应标记 is_empty，不生成排名（空数据不虚构）。"""
    state = _run_analyze([], ["region", "sales_amount"])
    assert state["analysis"]["is_empty"] is True
    assert "ranking" not in state["analysis"]


def test_single_null_row_is_empty():
    """单行全 NULL（SUM 对空集返回 NULL）应视为空数据。"""
    state = _run_analyze([[None]], ["sales_amount"])
    assert state["analysis"]["is_empty"] is True


def test_trend_growth_and_period_over_period():
    """时间序列应计算首末增长率和相邻环比（P2-1）。"""
    rows = [
        ["2026-10-01", 100],
        ["2026-10-02", 120],
        ["2026-10-03", 150],
    ]
    state = _run_analyze(rows, ["order_date", "order_count"])

    trend = state["analysis"]["trend"]
    assert trend["is_time_series"] is True
    # 首末增长率：(150 - 100) / 100 = 50%
    assert trend["growth_rate"] == 50.0
    # 相邻环比：[20%, 25%]
    assert trend["period_over_period"] == [20.0, 25.0]


def test_trend_sorts_by_time_before_growth():
    """日期乱序时应先按时间升序排序再计算增长率（P1-3）。"""
    rows = [
        ["2026-10-03", 150],
        ["2026-10-01", 100],
        ["2026-10-02", 120],
    ]
    state = _run_analyze(rows, ["order_date", "order_count"])

    trend = state["analysis"]["trend"]
    assert trend["is_time_series"] is True
    # 排序后：100 -> 120 -> 150，首末增长率仍为 50%
    assert trend["growth_rate"] == 50.0
    # 相邻环比仍为 [20%, 25%]（按时间顺序）
    assert trend["period_over_period"] == [20.0, 25.0]


def _run_comparison(rows, *, truncated=False):
    state = new_state("本月GMV较上月变化了多少，主要来自哪些渠道？", "req-comparison")
    state["intent"] = {
        "analysis_kind": "contribution", "metric_id": "gmv", "dimensions": ["渠道"],
        "time_range": "本月", "comparison_time_range": "上月",
    }
    state["query_plan"] = {"source": "catalog"}
    state["query_columns"] = ["dimension", "metric_current", "metric_comparison"]
    state["query_result"] = rows
    state["query_truncated"] = truncated
    return analyze_data(state)["analysis"]


def test_comparison_separates_zero_baseline_from_unknown_value():
    analysis = _run_comparison([["渠道甲", Decimal("12.50"), 0], ["渠道乙", None, 0]])
    contribution = analysis["contribution"]
    assert contribution["current_total"] == "12.50"
    assert contribution["comparison_total"] == "0"
    assert contribution["change_rate"] is None
    first, second = analysis["comparison"][0]["rows"]
    assert first == {"current": "12.50", "comparison": "0", "change": "12.50", "change_rate": None}
    assert second["current"] == "0"
    assert second["change"] == "0"

    absent = _run_comparison([["渠道甲", 12, None]])
    assert "contribution" not in absent
    assert absent["comparison"][0]["rows"] == [
        {"current": "12", "comparison": None, "change": None, "change_rate": None}
    ]


def test_truncated_comparison_does_not_produce_global_contribution():
    analysis = _run_comparison([["渠道甲", 6, 4]], truncated=True)
    assert analysis["comparison_truncated"] is True
    assert "contribution" not in analysis
    assert analysis["comparison"][0]["rows"][0]["change_rate"] == "50.00"
