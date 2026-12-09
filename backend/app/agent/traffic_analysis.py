"""按会话顺序计算漏斗，并用已关联订单做广告投入归因。"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal

from app.agent.traffic_metrics import STEPS, TRAFFIC_WINDOW_DAYS
from app.database.executor import QueryResult


@dataclass
class Session:
    channel: str
    user: int | None
    started_at: datetime
    order: int | None
    events: list[tuple[str, datetime]] = field(default_factory=list)


@dataclass
class Channel:
    counts: list[int] = field(default_factory=lambda: [0, 0, 0, 0])
    paid: Decimal = Decimal(0)
    acquired: set[int] = field(default_factory=set)


def _rate(numerator: int, denominator: int) -> Decimal | None:
    return (Decimal(numerator) * 100 / denominator).quantize(Decimal("0.01")) if denominator else None


def _qualify(session: Session, payments: list) -> tuple[int, list]:
    """只计每一步首次按序发生的事件，支付必须对应本会话的订单。"""
    deadline = session.started_at + timedelta(days=TRAFFIC_WINDOW_DAYS)
    previous = None
    for index, kind in enumerate(("visit", "product_view", "add_to_cart")):
        timestamp = next((
            timestamp for event, timestamp in session.events
            if event == kind and session.started_at <= timestamp < deadline
            and (previous is None or previous < timestamp)
        ), None)
        if timestamp is None:
            return index, []
        previous = timestamp
    paid = [
        record for record in payments
        if previous < record[2] < deadline and (session.user is None or record[0] == session.user)
    ]
    return (4, paid) if paid else (3, [])


def _group_sessions(inputs: dict[str, QueryResult]) -> dict[str, Channel]:
    by_order = defaultdict(list)
    first_by_buyer = {}
    for payment in inputs["payments"].rows:
        buyer, order = payment[:2]
        by_order[order].append(payment)
        first_by_buyer.setdefault(buyer, payment)

    sessions = {}
    for row in inputs["events"].rows:
        identifier, user, channel, started, order, event, timestamp = row[:7]
        session = sessions.setdefault(identifier, Session(channel, user, started, order))
        if event is not None:
            session.events.append((event, timestamp))

    groups = defaultdict(Channel)
    for session in sessions.values():
        reached, payments = _qualify(session, by_order.get(session.order, []))
        group = groups[session.channel]
        for index in range(reached):
            group.counts[index] += 1
        if payments:
            group.paid += sum(record[3] for record in payments)
            buyer = payments[0][0]
            if first_by_buyer[buyer] in payments:
                group.acquired.add(buyer)
    return dict(groups)


def _window_metadata(inputs: dict[str, QueryResult]) -> dict:
    if inputs["events"].rows:
        observed, start, requested_end = inputs["events"].rows[0][7:10]
    elif inputs.get("spend") and inputs["spend"].rows:
        observed, start, requested_end = inputs["spend"].rows[0][3:6]
    else:
        return {}
    end = min(requested_end, observed - timedelta(days=TRAFFIC_WINDOW_DAYS))
    return {
        "period_start": str(start), "period_end_exclusive": str(end),
        "complete_days": max(0, (end - start).days), "observed_through": str(observed - timedelta(days=1)),
        "maturity_days": TRAFFIC_WINDOW_DAYS, "cut_short": end < requested_end,
    }


def _funnel(task: dict, groups: dict[str, Channel], metadata: dict) -> tuple[list[str], list]:
    start, end = task["start_step"], task["end_step"]
    totals = [sum(group.counts[i] for group in groups.values()) for i in range(len(STEPS))]
    transitions = [
        {"after": STEPS[i], "next": STEPS[i + 1], "lost": totals[i] - totals[i + 1],
         "drop_rate": _rate(totals[i] - totals[i + 1], totals[i])}
        for i in range(start, end)
    ]
    worst = max(transitions, key=lambda value: value["lost"], default=None)
    metadata.update({
        "overall_counts": totals, "conversion": _rate(totals[end], totals[start]),
        "start_step": STEPS[start], "end_step": STEPS[end], "worst_transition": worst,
    })
    if task["dimensions"]:
        rows = []
        for name, group in groups.items():
            before, after = group.counts[start], group.counts[end]
            if group.counts[0]:
                rows.append([name, *group.counts, _rate(after, before), _rate(before - after, before)])
        rows.sort(key=lambda row: (row[-1] is None, -(row[-1] or 0), row[0]))
        metadata["worst_channel"] = (
            {"name": rows[0][0], "drop": rows[0][-1]} if rows and rows[0][-1] is not None else None
        )
        return ["channel", "visit", "view", "cart", "paid", "conversion", "drop"], rows

    rows = []
    if totals[0]:
        for i, step in enumerate(STEPS):
            previous = totals[i - 1] if i else None
            lost = previous - totals[i] if previous is not None else None
            rows.append([step, totals[i], _rate(totals[i], previous) if i else Decimal(100), lost,
                         _rate(lost, previous) if previous else None])
    return ["step", "sessions", "step_rate", "lost", "drop_rate"], rows


def _marketing(
    task: dict, groups: dict[str, Channel], inputs: dict[str, QueryResult], metadata: dict,
) -> tuple[list[str], list]:
    columns = ["channel", "spend", "attributed_paid", "acquired", "cac", "roas"]
    if not metadata["complete_days"]:
        return columns, []
    by_channel = {row[0]: (row[1], row[2]) for row in inputs["spend"].rows}
    channels = sorted(set(by_channel) | set(groups))
    missing_spend = []
    rows = []
    has_traffic = any(group.counts[0] for group in groups.values())

    def metric_row(name, spend, paid, acquired):
        if not has_traffic:
            return [name, spend, None, None, None, None]
        return [
            name, spend, paid, acquired,
            (spend / acquired).quantize(Decimal("0.01")) if spend is not None and acquired else None,
            (paid / spend).quantize(Decimal("0.01")) if spend else None,
        ]

    for name in channels:
        spend, coverage = by_channel.get(name, (None, 0))
        if coverage != metadata["complete_days"]:
            missing_spend.append(name)
            spend = None
        group = groups.get(name, Channel())
        rows.append(metric_row(name, spend, group.paid, len(group.acquired)))
    buyers = set().union(*(group.acquired for group in groups.values()))
    metadata["missing_spend_channels"] = missing_spend
    total_spend = None if missing_spend else sum((row[1] for row in rows), Decimal(0))
    total = metric_row("全渠道", total_spend, sum((group.paid for group in groups.values()), Decimal(0)), len(buyers))
    metadata["totals"] = dict(zip(columns[1:], total[1:]))
    metadata["has_traffic"] = has_traffic
    return columns, rows if task["dimensions"] else [total]


def aggregate_traffic(task: dict, inputs: dict[str, QueryResult]) -> tuple[QueryResult, dict]:
    metadata = _window_metadata(inputs)
    if not metadata:
        return QueryResult(), {}
    groups = _group_sessions(inputs)
    if task["traffic_metric"] == "marketing":
        columns, rows = _marketing(task, groups, inputs, metadata)
    else:
        columns, rows = _funnel(task, groups, metadata)
    return QueryResult(columns, rows, len(rows)), metadata


def describe_traffic(task: dict, summary: dict) -> tuple[str, list[str]]:
    limits = [
        f"按访问日期归属，统计窗口为 {summary['period_start']} 至 {summary['period_end_exclusive']}（不含）。"
        "仅纳入已完成 7 天观察的会话。",
    ]
    if task["traffic_metric"] == "marketing":
        totals = summary["totals"]
        cac = f"{totals['cac']:,.2f} 元/人" if totals["cac"] is not None else "暂无法计算"
        roas = f"{totals['roas']:,.2f} 倍" if totals["roas"] is not None else "暂无法计算"
        spend = f"{totals['spend']:,.2f} 元" if totals["spend"] is not None else "数据不完整"
        if summary["has_traffic"]:
            answer = f"广告花费 {spend}，归因支付金额 {totals['attributed_paid']:,.2f} 元，归因新客 {totals['acquired']} 人。获客成本 {cac}，广告投入产出比 {roas}。"
        else:
            answer = f"广告花费 {spend}。这个统计期没有可用的访问记录，暂无法计算支付归因、获客成本和广告投入产出比。"
        limits.append("仅归因给在 7 天内经过访问、浏览、加购并关联订单的会话。支付金额未扣退款，广告花费和事件来自模拟数据。")
        if summary["missing_spend_channels"]:
            limits.append("广告花费每日覆盖不完整的渠道：" + "、".join(summary["missing_spend_channels"]) + "。")
        return answer, limits

    visit, view, cart, paid = summary["overall_counts"]
    answer = f"访问 {visit}、浏览 {view}、加购 {cart}、成功支付 {paid} 个会话。"
    conversion = summary["conversion"]
    if conversion is not None:
        answer += f"{summary['start_step']}到{summary['end_step']}的转化率为 {conversion:.2f}%。"
    limits.append("每个会话在每一步最多计一次。事件必须依次发生，支付通过会话关联订单核对。")
    return answer, limits
