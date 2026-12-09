"""从完整的成功支付记录计算可核对的用户经营指标。"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.agent.customer_metrics import BUYERS, CHURN, REPEAT, RETENTION, SEGMENTS
from app.database.executor import QueryResult


@dataclass(frozen=True)
class Payment:
    buyer: int
    order: int
    paid_at: datetime
    amount: Decimal
    region: str
    channel: str

    @property
    def day(self) -> date:
        return self.paid_at.date()


def _month(day: date, offset: int = 0) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + offset, 12)
    return date(year, month + 1, 1)


def _window(period: str, end: date) -> tuple[date, date]:
    if period in ("上月", "上个月", "上月底", "上个月底", "上月末"):
        return _month(end, -1), _month(end)
    if period in ("本月", "这个月", "本月底", "本月末", "今天"):
        return _month(end), end
    if period in ("本周", "这周", "上周", "上星期"):
        monday = end - timedelta(days=end.weekday())
        return (monday - timedelta(days=7), monday) if period.startswith("上") else (monday, end)
    if period in ("昨天", "前天"):
        to = end if period == "昨天" else end - timedelta(days=1)
        return to - timedelta(days=1), to
    days = int("".join(character for character in period if character.isdigit()))
    return end - timedelta(days=days), end


def _percent(count: int, base: int) -> Decimal | None:
    return (Decimal(count) * 100 / base).quantize(Decimal("0.01")) if base else None


def _group_of(payment: Payment, task: dict) -> str:
    dimensions = task.get("dimensions", [])
    if not dimensions:
        return "全渠道"
    return payment.channel if dimensions[0] in ("渠道", "销售渠道") else payment.region


def _repeat_stats(payments: list[Payment]) -> tuple[int, int, Decimal | None]:
    buyers = defaultdict(set)
    for payment in payments:
        buyers[payment.buyer].add(payment.order)
    repeat = sum(len(orders) >= 2 for orders in buyers.values())
    return len(buyers), repeat, _percent(repeat, len(buyers))


def _churn_events(
    history: dict[int, list[Payment]], start: date, end: date, snapshot: bool,
) -> dict[int, Payment]:
    affected = {}
    for buyer, purchases in history.items():
        purchases = [purchase for purchase in purchases if purchase.day < end]
        if not purchases:
            continue
        if snapshot:
            latest = purchases[-1]
            if latest.day + timedelta(days=90) < end:
                affected[buyer] = latest
            continue
        for index, purchase in enumerate(purchases):
            threshold = purchase.day + timedelta(days=90)
            next_purchase = purchases[index + 1].day if index + 1 < len(purchases) else end
            if start <= threshold < end and threshold < next_purchase:
                affected[buyer] = purchase
    return affected


def _cohort_rows(
    history: dict[int, list[Payment]], observed_end: date, months: int,
) -> list[list[Any]]:
    cohorts = defaultdict(list)
    earliest = _month(observed_end, -months)
    latest = _month(observed_end)
    for purchases in history.values():
        first_month = _month(purchases[0].day)
        if earliest <= first_month < latest:
            cohorts[first_month].append({_month(purchase.day) for purchase in purchases})
    rows = []
    for cohort, member_months in sorted(cohorts.items()):
        for offset in range(1, 4):
            target = _month(cohort, offset)
            returned = (
                sum(target in active for active in member_months)
                if _month(target, 1) <= observed_end else None
            )
            rows.append([
                cohort.strftime("%Y-%m"), offset, len(member_months), returned,
                _percent(returned, len(member_months)) if returned is not None else None,
            ])
    return rows


def aggregate_customer_results(task: dict, raw: QueryResult) -> tuple[QueryResult, dict]:
    """只返回汇总结果，购买明细不进入 AgentState、报告或前端。"""
    if not raw.rows:
        return QueryResult(), {}
    transactions = [Payment(*row[:6]) for row in raw.rows]
    observed_end = raw.rows[0][6]
    # SQL 已按支付时间和支付 ID 排序。对留存与流失，一笔订单只产生一次购买。
    first_orders: dict[int, Payment] = {}
    for payment in transactions:
        first_orders.setdefault(payment.order, payment)
    history = defaultdict(list)
    for purchase in first_orders.values():
        history[purchase.buyer].append(purchase)

    kind, mode = task["customer_metric"], task["customer_mode"]
    anchor = _month(observed_end)
    metadata: dict = {"observed_through": str(observed_end - timedelta(days=1))}

    if kind == RETENTION:
        rows = _cohort_rows(history, observed_end, task["months"])
        columns = ["cohort", "month_offset", "cohort_size", "returned_users", "retention_rate"]
        return QueryResult(columns, rows, len(rows)), metadata

    if mode == "trend":
        rows = []
        for offset in range(-task["months"], 0):
            start, end = _month(anchor, offset), _month(anchor, offset + 1)
            month = start.strftime("%Y-%m")
            if kind == REPEAT:
                rows.append([month, *_repeat_stats([item for item in transactions if start <= item.day < end])])
            else:
                rows.append([month, len(_churn_events(history, start, end, snapshot=False))])
        columns = ["month", "buyer_count", "repeat_count", "repeat_rate"] if kind == REPEAT else ["month", "churned"]
        return QueryResult(columns, rows, len(rows)), metadata

    start, end = _window(task["time_range"], observed_end)
    metadata.update({"period_start": str(start), "period_end_exclusive": str(end)})
    period_payments = [item for item in transactions if start <= item.day < end]
    group_requested = bool(task.get("dimensions"))
    if kind == CHURN:
        affected = _churn_events(history, start, end, snapshot=mode == "snapshot")
        metadata["unique_buyers"] = len(affected)
        if group_requested:
            groups = defaultdict(int)
            for last_purchase in affected.values():
                groups[_group_of(last_purchase, task)] += 1
            rows = [[group, count] for group, count in sorted(groups.items(), key=lambda item: (-item[1], item[0]))]
            columns = ["dimension", "churned"]
        else:
            rows, columns = [[len(affected)]], ["churned"]
    elif kind == REPEAT:
        rows = [list(_repeat_stats(period_payments))]
        columns = ["buyer_count", "repeat_count", "repeat_rate"]
    elif kind == BUYERS:
        buyers = defaultdict(set)
        for payment in period_payments:
            buyers[_group_of(payment, task)].add(payment.buyer)
        metadata["unique_buyers"] = len({payment.buyer for payment in period_payments})
        if group_requested:
            rows = [[name, len(users)] for name, users in sorted(buyers.items())]
            columns = ["dimension", "buyer_count"]
        else:
            rows, columns = [[metadata["unique_buyers"]]], ["buyer_count"]
    elif kind == SEGMENTS:
        segments = defaultdict(lambda: [set(), set(), Decimal(0), Decimal(0)])
        new_buyers, returning_buyers = set(), set()
        total_paid = Decimal(0)
        for payment in period_payments:
            new = history[payment.buyer][0].day >= start
            values = segments[_group_of(payment, task)]
            index = 0 if new else 1
            values[index].add(payment.buyer)
            values[index + 2] += payment.amount
            (new_buyers if new else returning_buyers).add(payment.buyer)
            total_paid += payment.amount
        metadata.update({
            "new_buyers": len(new_buyers), "returning_buyers": len(returning_buyers),
            "unique_buyers": len(new_buyers) + len(returning_buyers), "total_paid": str(total_paid),
        })
        rows = [[name, len(new), len(returning), new_paid, returning_paid]
                for name, (new, returning, new_paid, returning_paid) in sorted(segments.items())]
        columns = ["dimension", "new_customers", "returning_customers", "new_paid", "returning_paid"]
    return QueryResult(columns, rows, len(rows)), metadata


def describe_customer_result(task: dict, summary: dict, rows: list) -> tuple[str, list[str]]:
    kind, mode = task["customer_metric"], task["customer_mode"]
    period = task["time_range"]
    limitations = [f"统计基于订单与成功支付记录，数据观察截至 {summary['observed_through']}。"]
    if kind == SEGMENTS:
        answer = (
            f"{period}全局去重后有 {summary['new_buyers']} 位新客、{summary['returning_buyers']} 位老客，"
            f"成功支付合计 {Decimal(summary['total_paid']):,.2f} 元。"
        )
        limitations.append("新老客按首次成功支付时间划分。同一用户可出现在多个渠道，汇总人数已跨渠道去重。")
    elif kind == BUYERS:
        answer = f"{period}有 {summary['unique_buyers']} 位用户完成成功支付。已跨渠道去重。"
    elif kind == REPEAT:
        if mode == "trend":
            answer = f"已统计最近 {len(rows)} 个完整月的购买用户数、复购用户数和复购率。"
        else:
            buyers, repeat, rate = rows[0]
            rate_text = f"复购率为 {rate:.2f}%。" if buyers else "统计期内没有购买用户，复购率暂无分母。"
            answer = f"{period}有 {buyers} 位购买用户，其中 {repeat} 人复购。{rate_text}"
        limitations.append("同一统计期内至少两笔不同订单有成功支付才计入复购。")
    elif kind == CHURN:
        if mode == "trend":
            answer = f"已统计最近 {len(rows)} 个完整月各自新增的购买流失人数。"
        elif mode == "snapshot":
            as_of = date.fromisoformat(summary["period_end_exclusive"]) - timedelta(days=1)
            answer = f"截至 {as_of}，有 {summary['unique_buyers']} 位曾购买用户已连续至少 90 天未再次购买。"
        else:
            answer = f"{period}有 {summary['unique_buyers']} 位用户在统计期内新达到连续 90 天未购买。"
        limitations.append("购买流失按订单首次成功支付记录判断；同一统计期内去重。渠道按达到阈值前最近一次购买归属。")
    else:
        answer = f"已统计 {len({row[0] for row in rows})} 个首购月的购买留存。横轴为首购后第 1、2、3 个自然月。"
        limitations.append("留存率以首购批次人数为分母。未完整观察的月份留空。首购按当前可见交易历史识别。")
    return answer, limitations
