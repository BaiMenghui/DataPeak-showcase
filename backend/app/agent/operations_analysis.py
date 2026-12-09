"""Calculate inventory and fulfillment results from one database snapshot."""
from collections import defaultdict
from datetime import timedelta
from statistics import mean

from app.agent.operations_metrics import LABELS, STOCK
from app.database.executor import QueryResult

SLA = timedelta(hours=48)


def _result(columns: str, rows: list) -> QueryResult:
    return QueryResult(columns.split(), rows, len(rows))


def _stock(task: dict, inputs: dict) -> tuple[QueryResult, dict]:
    mode, warehouse, product = task["operation_metric"], task["warehouse"], task["product"]
    snapshots = defaultdict(dict)
    for w, pid, day, qty in inputs["snapshots"].rows:
        snapshots[w, pid][day] = qty
    rows = []
    summary = {"missing": 0, "observed": 0, "stockouts": 0, "all_missing_items": 0}
    for w, pid, name, start, end, observed_on in inputs["items"].rows:
        if (warehouse and w != warehouse) or (product and name != product):
            continue
        end = min(end, observed_on + timedelta(days=1))
        day_count = (end - start).days
        if day_count <= 0:
            continue
        values = snapshots.get((w, pid), {})
        missing = day_count - len(values)
        zero = sum(qty == 0 for qty in values.values())
        summary["missing"] += missing
        summary["observed"] += len(values)
        summary["stockouts"] += zero
        summary["all_missing_items"] += not values
        if mode == "rank" and zero:
            rows.append([name, zero, missing, len(values), pid])
        elif mode == "today" and (qty := values.get(start)) in (0, None):
            rows.append([w, name, qty, "缺货" if qty == 0 else "缺快照"])
        elif mode == "stock_trend":
            for offset in range(day_count):
                day = start + timedelta(days=offset)
                rows.append([day.isoformat(), values.get(day)])
            summary["matching_products"] = summary.get("matching_products", 0) + 1
    if mode == "rank":
        rows.sort(key=lambda row: (-row[1], row[0], row[4]))
        return _result("product stockout_days missing_days observed_days", [row[:4] for row in rows[:task["limit"]]]), summary
    if mode == "today":
        return _result("warehouse product available_qty stock_status", sorted(rows)), summary
    if summary.get("matching_products", 0) != 1:
        rows = []
    return _result("date available_qty", rows), summary


def _percent(count: int, total: int) -> float | None:
    return round(100 * count / total, 2) if total else None


def _fulfillment(task: dict, inputs: dict) -> tuple[QueryResult, dict]:
    mode = task["operation_metric"]
    groups = defaultdict(list)
    coverage = {"paid_orders": 0, "unknown_orders": 0, "tracked_orders": 0}
    for channel, paid, tracking_id, shipped, delivered, now in inputs["orders"].rows:
        coverage["paid_orders"] += 1
        if tracking_id is None or (shipped is not None and shipped < paid):
            coverage["unknown_orders"] += 1
            continue
        coverage["tracked_orders"] += 1
        delay = shipped - paid if shipped is not None and shipped <= now else None
        signed = delay is not None and delivered is not None and shipped <= delivered <= now
        due = now - paid > SLA or (delay is not None and now - paid == SLA)
        key = ""
        if task["dimensions"] == ["渠道"]:
            key = channel
        elif mode == "shipping_trend":
            key = paid.date().isoformat()
        groups[key].append((delay, signed, due))

    prefix = "channel " if task["dimensions"] == ["渠道"] else ""
    columns = {
        "speed": "channel avg_hours shipped", "shipping_trend": "date avg_hours shipped",
        "sla": "channel on_time_rate late_rate mature", "backlog": prefix + "overdue",
        "delivery": prefix + "delivery_rate delivered shipped",
    }[mode]
    rows = []
    for key, orders in sorted(groups.items()):
        delays = [delay.total_seconds() / 3600 for delay, _, _ in orders if delay is not None]
        if mode in ("speed", "shipping_trend"):
            rows.append([key, round(mean(delays), 2) if delays else None, len(delays)])
        elif mode == "sla":
            mature = [delay for delay, _, due in orders if due]
            on_time = sum(delay is not None and delay <= SLA for delay in mature)
            rows.append([key, _percent(on_time, len(mature)), _percent(len(mature) - on_time, len(mature)), len(mature)])
        elif mode == "backlog":
            rows.append(([key] if key else []) + [sum(delay is None and due for delay, _, due in orders)])
        else:
            signed = sum(signed for _, signed, _ in orders)
            rows.append(([key] if key else []) + [_percent(signed, len(delays)), signed, len(delays)])
    if mode == "speed":
        rows.sort(key=lambda row: (row[1] is None, -(row[1] or 0), row[0]))
    return _result(columns, rows), coverage


def aggregate_operations(task: dict, inputs: dict) -> tuple[QueryResult, dict]:
    return _stock(task, inputs) if task["operation_metric"] in STOCK else _fulfillment(task, inputs)


def describe_operations(task: dict, summary: dict, rows: list) -> tuple[str, list[str]]:
    mode = task["operation_metric"]
    if mode in STOCK:
        limitations = ["日快照为零记作缺货。缺失快照单独统计。统计使用已出现过快照的仓库与商品组合。"]
        coverage = f"查询范围内有 {summary['observed']} 条快照，缺少 {summary['missing']} 条。"
        if mode == "rank":
            if summary["all_missing_items"]:
                coverage += f"其中 {summary['all_missing_items']} 个商品全期缺快照。"
            answer = f"{rows[0][0]}的已确认缺货天数最多，为 {rows[0][1]} 天。" if rows else "所选范围内没有确认的缺货天数。"
        elif mode == "today":
            answer = f"{task['warehouse'] or '所选仓库'}今天确认有 {summary['stockouts']} 个仓库商品组合缺货。"
        elif summary.get("matching_products", 0) > 1:
            answer = "这个仓库有多个同名商品，无法确定唯一的库存趋势。"
        else:
            answer = f"已查询{task['product']}在{task['warehouse']}的日库存。" if rows else "未查到该仓库与商品的快照记录。"
        if not summary["observed"]:
            answer = "所选范围内没有可用库存快照。" if not summary.get("matching_products") else answer
        return f"{answer}{coverage}", limitations

    limitations = ["按首次成功正额支付时间筛选订单，排除取消订单。时长从首次成功正额支付起算。"]
    if summary["unknown_orders"]:
        limitations.append(f"有 {summary['unknown_orders']} 笔已支付订单缺少有效履约记录，已从履约统计中排除。")
    if mode == "sla":
        limitations.append("按时率基于已到48小时时限的已跟踪订单，时限内发货记为按时，仍未发货且超过时限计入超时。")
    if mode == "delivery":
        limitations.append("签收率等于截至查询时已签收订单数除以已发货订单数。")
    if not rows:
        return "所选范围内没有可用于统计的履约记录。", limitations
    if mode == "speed" and rows[0][1] is not None:
        return f"{rows[0][0]}平均发货最慢，为 {rows[0][1]:g} 小时（{rows[0][2]} 笔已发货订单）。", limitations
    if mode == "backlog":
        return f"{task['time_range']}，超过48小时仍未发货的已跟踪订单有 {sum(row[-1] for row in rows)} 笔。", limitations
    if mode == "delivery" and not task["dimensions"] and rows[0][0] is not None:
        rate, signed, shipped = rows[0]
        return f"{task['time_range']}已发货订单的签收率为 {rate:g}%（{signed}/{shipped} 笔）。", limitations
    value_index = 1 if task["dimensions"] else 0
    if all(row[value_index] is None for row in rows):
        return f"{task['time_range']}暂无可计算{LABELS[mode]}的履约记录。", limitations
    return f"已按{'渠道' if task['dimensions'] == ['渠道'] else '支付日'}汇总{task['time_range']}的{LABELS[mode]}。", limitations
