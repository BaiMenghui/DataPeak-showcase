from app.agent.chart_spec import build_chart_spec
from app.agent.state import new_state
from app.agent.visualization_skill import visualize


def test_comparison_binds_aliases_even_when_values_come_first():
    spec = build_chart_spec(
        {"intent": {"time_range": "本月", "comparison_time_range": "上月"}},
        ["cnt_comparison", "region", "cnt_current"],
        [[35, "华东", 42], [50, "华南", 68]],
    )
    assert spec["chart_type"] == "grouped_bar"
    assert spec["labels"] == ["华东", "华南"]
    assert [item["data"] for item in spec["series"]] == [[42, 68], [35, 50]]


def test_unsuitable_pie_uses_bar_and_keeps_negative_results():
    spec = build_chart_spec(
        {"chart_type": "pie", "user_question": "各渠道贡献占比"},
        ["dimension", "amount"],
        [["渠道一", 8], ["渠道二", -3]],
    )
    assert spec["chart_type"] == "bar"
    assert "pie" not in spec["available_types"]
    assert spec["values"] == [8, -3]


def test_time_series_orders_calendar_dates_and_keeps_missing_points():
    spec = build_chart_spec(
        {"user_question": "库存趋势"},
        ["date", "available_qty"],
        [["2026-11-20", 9], ["2026-11-2", 3], ["2026-11-3", None]],
    )
    assert spec["chart_type"] == "line"
    assert spec["unit"] == "件"
    assert spec["labels"] == ["2026-11-2", "2026-11-3", "2026-11-20"]
    assert spec["series"][0]["data"] == [3, None, 9]


def test_numeric_identifiers_are_dimensions_and_mixed_units_use_views():
    spec = build_chart_spec(
        {"user_question": "各商品购买人数、销售额和退款金额"},
        ["product_id", "buyer_count", "sales_amount", "refund_amount"],
        [[1001, 10, 175, 4], [1002, 7, 240, 10]],
    )
    assert spec["labels"] == ["1001", "1002"]
    assert [view["unit"] for view in spec["views"]] == ["人", "元"]
    assert [[series["data"] for series in view["series"]] for view in spec["views"]] == [
        [[10, 7]], [[175, 240], [4, 10]],
    ]


def test_mixed_unit_comparison_keeps_each_period_in_the_corresponding_view():
    spec = build_chart_spec(
        {"intent": {"time_range": "本月", "comparison_time_range": "上月"}},
        ["channel", "paid_amount_comparison", "orders_current", "orders_comparison", "paid_amount_current"],
        [["自营", 120, 6, 5, 180]],
    )
    assert spec["chart_type"] == "grouped_bar"
    assert [view["unit"] for view in spec["views"]] == ["笔", "元"]
    assert [[series["data"] for series in view["series"]] for view in spec["views"]] == [
        [[6], [5]], [[180], [120]],
    ]


def test_visualization_keeps_table_when_columns_are_ambiguous():
    state = new_state("看业务结果", "req-chart")
    state["query_columns"] = ["channel", "amount", "amount"]
    state["query_result"] = [["自营", 60, 28]]
    result = visualize(state)
    assert result["chart_config"]["chart_type"] == "none"
    assert "结果表" in result["chart_config"]["reason"]
    assert result["query_result"] == [["自营", 60, 28]]
    assert not result["final_error"]
    assert result["trace"][0]["node_name"] == "visualization_skill"
