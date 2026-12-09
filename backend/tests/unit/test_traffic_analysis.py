from datetime import date, datetime, timedelta
from decimal import Decimal

from app.agent.traffic_analysis import aggregate_traffic
from app.agent.traffic_metrics import resolve_traffic_task
from app.database.executor import QueryResult


def fixture_inputs():
    started = datetime(2026, 10, 10, 10)
    observed, start, end = date(2026, 11, 20), date(2026, 10, 1), date(2026, 11, 1)
    events = []
    for key, buyer, order, channel, times in (
        ("a1", 1, 101, "A", [("visit", 0), ("product_view", 3), ("product_view", 4), ("add_to_cart", 10)]),
        ("a2", None, None, "A", [("visit", 0), ("product_view", 5)]),
        ("a3", None, None, "A", [("visit", 0), ("add_to_cart", 2), ("product_view", 5)]),
        ("b1", 4, 104, "B", [("visit", 0), ("product_view", 3), ("add_to_cart", 10)]),
        ("b2", 1, 105, "B", [("visit", 0), ("product_view", 3), ("add_to_cart", 10)]),
        ("b3", None, None, "B", [("visit", 0)]),
    ):
        events.extend(
            [key, buyer, channel, started, order, event, started + timedelta(minutes=minute), observed, start, end]
            for event, minute in times
        )
    payments = [
        [buyer, order, started + timedelta(minutes=minute), Decimal(amount)]
        for buyer, order, minute, amount in (
            (4, 104, 7, "100"), (1, 101, 20, "100"), (1, 101, 21, "20"), (1, 105, 28, "80"),
            (4, 104, 7 * 24 * 60, "20"),
        )
    ]
    return {
        "events": QueryResult(rows=events), "payments": QueryResult(rows=payments),
        "spend": QueryResult(rows=[
            ["A", Decimal("100"), 31, observed, start, end], ["B", Decimal("200"), 31, observed, start, end],
        ]),
    }


def test_funnel_counts_ordered_unique_steps_and_excludes_outside_payments():
    task = resolve_traffic_task("上月从访问到支付的转化率是多少？哪一步流失最多？")
    result, summary = aggregate_traffic(task, fixture_inputs())
    assert [row[1] for row in result.rows] == [6, 5, 3, 2]
    assert summary["conversion"] == Decimal("33.33")
    assert summary["worst_transition"] == {
        "after": "浏览商品", "next": "加购", "lost": 2, "drop_rate": Decimal("40.00"),
    }
    cart_task = resolve_traffic_task("上月哪个渠道加购后流失最严重？")
    _, cart_summary = aggregate_traffic(cart_task, fixture_inputs())
    assert cart_summary["start_step"] == "加购"
    assert cart_summary["worst_channel"] == {"name": "B", "drop": Decimal("50.00")}


def test_marketing_credits_one_first_payment_and_keeps_amounts_reconciled():
    task = resolve_traffic_task("上月各渠道的获客成本和广告投入产出比是多少？")
    result, summary = aggregate_traffic(task, fixture_inputs())
    assert result.rows == [
        ["A", Decimal("100"), Decimal("120"), 1, Decimal("100.00"), Decimal("1.20")],
        ["B", Decimal("200"), Decimal("80"), 0, None, Decimal("0.40")],
    ]
    assert summary["totals"]["acquired"] == 1
    assert summary["totals"]["spend"] == 300
    assert summary["totals"]["attributed_paid"] == 200
    assert summary["totals"]["cac"] == Decimal("300.00")
    assert summary["totals"]["roas"] == Decimal("0.67")


def test_missing_ad_cost_never_produces_a_partial_global_ratio():
    task = resolve_traffic_task("上月ROAS是多少？")
    inputs = fixture_inputs()
    inputs["spend"].rows[1][2] = 30
    result, summary = aggregate_traffic(task, inputs)
    assert summary["missing_spend_channels"] == ["B"]
    assert result.rows == [["全渠道", None, Decimal("200"), 1, None, None]]


def test_spend_without_available_traffic_leaves_attribution_unavailable():
    task = resolve_traffic_task("上月ROAS是多少？")
    inputs = fixture_inputs()
    inputs["events"] = QueryResult()
    result, summary = aggregate_traffic(task, inputs)
    assert summary["has_traffic"] is False
    assert result.rows == [["全渠道", Decimal("300"), None, None, None, None]]
