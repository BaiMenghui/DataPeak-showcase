from datetime import date, datetime, timedelta
from decimal import Decimal

from app.agent.customer_analysis import aggregate_customer_results
from app.agent.customer_metrics import resolve_customer_task
from app.database.executor import QueryResult


def calculate(question, payments, observed_end=date(2026, 11, 20)):
    raw = QueryResult(rows=[
        [buyer, order, datetime.fromisoformat(day), Decimal(amount), "华东", channel, observed_end]
        for buyer, order, day, amount, channel in sorted(payments, key=lambda row: row[2])
    ])
    return aggregate_customer_results(resolve_customer_task(question), raw)


def test_new_and_returning_customers_are_deduplicated_per_channel_and_globally():
    rows, summary = calculate("本月各渠道的新客和老客分别有多少人，贡献了多少支付金额？", [
        (1, 1, "2026-10-10", "20", "线上"),
        (1, 2, "2026-11-02", "30", "线上"),
        (1, 3, "2026-11-03", "40", "线下"),
        (2, 4, "2026-11-03", "10", "线上"),
        (2, 4, "2026-11-04", "15", "线上"),
        (2, 5, "2026-11-05", "35", "线下"),
    ])
    by_channel = {row[0]: row[1:] for row in rows.rows}
    assert by_channel == {"线上": [1, 1, 25, 30], "线下": [1, 1, 35, 40]}
    assert (summary["new_buyers"], summary["returning_buyers"], summary["unique_buyers"]) == (1, 1, 2)
    assert Decimal(summary["total_paid"]) == 130


def test_repurchase_requires_two_distinct_successfully_paid_orders():
    rows, _ = calculate("本月复购率是多少？", [
        (1, 1, "2026-11-01", "10", "线上"),
        (1, 1, "2026-11-02", "20", "线上"),
        (2, 2, "2026-11-03", "10", "线上"),
        (2, 3, "2026-11-04", "10", "线下"),
    ])
    assert rows.rows == [[2, 1, Decimal("50.00")]]


def test_snapshot_and_new_churn_distinguish_recovery_and_day_90():
    end = date(2026, 11, 20)
    at_90 = str(end - timedelta(days=91))  # 截至最后已观察日，正好满 90 天。
    threshold = str(end - timedelta(days=1))
    payments = [
        (1, 1, at_90, "10", "线上"),  # 正好 90 天。
        (2, 2, str(end - timedelta(days=90)), "10", "线上"),  # 阈值落在尚未观察的今天。
        (3, 3, "2026-08-01", "10", "线下"),  # 在本月前已流失。
        (4, 4, "2026-08-20", "10", "线上"),  # 本月达到阈值后恢复。
        (4, 5, threshold, "10", "线下"),
        (5, 6, at_90, "10", "线上"),  # 阈值当天购买，从未达到流失口径。
        (5, 7, threshold, "10", "线上"),
    ]
    snapshot, _ = calculate("截至今天购买流失用户数是多少？", payments, end)
    newly, _ = calculate("本月新达到90天未购买的客户有多少？", payments, end)
    assert snapshot.rows == [[2]]
    assert newly.rows == [[2]]


def test_retention_distinguishes_unobserved_month_from_real_zero():
    rows, _ = calculate("最近6个月新客购买留存热力图", [
        (1, 1, "2026-08-01", "10", "线上"),
        (2, 2, "2026-08-02", "15", "线下"),
        (1, 3, "2026-09-03", "20", "线上"),
        (2, 2, "2026-10-10", "20", "线下"),  # 分次支付同一订单，不构成再次购买。
        (1, 4, "2026-11-02", "25", "线上"),  # 当前月观察未满。
    ])
    assert rows.rows == [
        ["2026-08", 1, 2, 1, Decimal("50.00")],
        ["2026-08", 2, 2, 0, Decimal("0.00")],
        ["2026-08", 3, 2, None, None],
    ]
