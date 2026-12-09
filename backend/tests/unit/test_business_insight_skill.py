from decimal import Decimal

import pytest

from app.agent.business_analysis import contribution_for
from app.agent.business_insight_skill import derive_business_insight
from app.agent.state import new_state


def _insight(task, columns, rows, analysis):
    state = new_state("业务洞察测试", "req-insight")
    state.update(intent=task, query_columns=columns, query_result=rows, analysis=analysis)
    return derive_business_insight(state)["business_insight"]


@pytest.mark.parametrize("changes, labels, expected", [
    ([8, 7, -10], ("主要增长拉动", "主要抵消项"), ("甲", "丙")),
    ([-8, -7, 10], ("主要下降来源", "主要抵消项"), ("甲", "丙")),
    ([5, 5, -10], ("最大正向变化", "最大负向变化"), ("乙", "丙")),
])
def test_gmv_drivers_follow_net_direction(changes, labels, expected):
    task = {"analysis_kind": "contribution", "metric_id": "gmv", "dimensions": ["渠道"],
            "time_range": "本月", "comparison_time_range": "上月"}
    columns = ["dimension", "metric_current", "metric_comparison"]
    rows = [[name, 20 + diff, 20] for name, diff in zip(("甲", "乙", "丙"), changes)]
    contribution = contribution_for(task, columns, rows)
    analysis = {"contribution": contribution}
    facts = _insight(task, columns, rows, analysis)["facts"]
    assert [fact["evidence"]["values"]["channel"] for fact in facts] == list(expected)
    for fact, label in zip(facts, labels):
        value = fact["evidence"]["values"]
        row = rows[fact["evidence"]["row_numbers"][0] - 1]
        assert label in fact["text"]
        assert Decimal(value["change"]) == row[1] - row[2]
        assert Decimal(value["net_change"]) == sum(changes)
    if not sum(changes):
        assert "并列" in facts[0]["text"]
        assert sorted(facts[0]["evidence"]["row_numbers"]) == [1, 2]
    assert _insight(task, columns, rows, {**analysis, "comparison_truncated": True}) == {}
    assert _insight(task, columns, rows, {}) == {}


def test_funnel_limits_stage_comparison_to_requested_segment():
    task = {"traffic_metric": "funnel", "start_step": 1, "end_step": 3, "dimensions": []}
    columns = ["step", "sessions", "step_rate", "lost", "drop_rate"]
    rows = [
        ["访问", 100, 100, None, None],
        ["浏览商品", 60, 60, 40, Decimal("40")],
        ["加购", 25, None, 35, Decimal("58.33")],
        ["成功支付", 5, None, 20, Decimal("80.00")],
    ]
    facts = _insight(task, columns, rows, {"traffic": {
        "period_start": "2026-10-01", "period_end_exclusive": "2026-11-01",
    }})["facts"]
    evidence = facts[0]["evidence"]
    assert "浏览商品到加购" in facts[0]["text"]
    assert evidence["row_numbers"] == [2, 3]
    assert evidence["values"]["lost_sessions"] == 35
    assert evidence["values"]["drop_rate"] == "58.33"


def test_funnel_channel_loss_discloses_small_cohort_and_coverage_gap():
    task = {"traffic_metric": "funnel", "start_step": 2, "end_step": 3, "dimensions": ["渠道"]}
    columns = ["channel", "visit", "view", "cart", "paid", "conversion", "drop"]
    rows = [["直播", 20, 10, 5, 0, Decimal(0), Decimal(100)],
            ["自营", 100, 80, 40, 10, Decimal(25), Decimal(75)]]
    result = _insight(task, columns, rows, {"traffic": {
        "period_start": "2026-11-01", "period_end_exclusive": "2026-11-16", "cut_short": True,
    }})
    fact = result["facts"][0]
    assert "流失率最高" in fact["text"]
    assert fact["evidence"]["row_numbers"] == [1]
    assert fact["evidence"]["values"]["lost_sessions"] == 5
    assert any("少于 30" in line for line in result["limitations"])
    assert any("尚未覆盖" in line for line in result["limitations"])
