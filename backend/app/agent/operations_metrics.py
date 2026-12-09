"""Recognize supported operations questions and build read-only input queries."""
import re

from app.agent.followup import TIME_PERIOD
from app.agent.metric_catalog import compact_question, period_bounds

INPUT_LIMIT = 100_000
OPERATIONS_QUESTION = re.compile(r"库存|缺货|发货|签收|履约")
CLARIFICATION = (
    "库存可查某仓当天缺货、某仓一段时间内的缺货排名、某仓某商品的可售库存趋势。"
    "履约可查渠道发货时长排名、日趋势、各渠道48小时按时发货率、超48小时待发货数和签收率。"
    "请明确指标和统计期，例如「最近30天各渠道的48小时按时发货率是多少？」"
)
LABELS = {
    "rank": "缺货天数", "today": "当前缺货", "stock_trend": "可售库存",
    "speed": "平均发货时长", "shipping_trend": "平均发货时长",
    "sla": "48小时按时发货率", "backlog": "超48小时待发货订单数", "delivery": "签收率",
}
COLUMNS = {
    "warehouse": "仓库", "product": "商品", "date": "日期", "channel": "渠道",
    "stockout_days": "缺货天数", "observed_days": "有快照天数", "missing_days": "缺快照天数",
    "available_qty": "可售库存（件）", "stock_status": "库存状态",
    "avg_hours": "平均发货时长（小时）", "shipped": "已发货订单数",
    "on_time_rate": "按时发货率（%）", "late_rate": "超时率（%）", "mature": "满48小时的已跟踪订单数",
    "overdue": "超48小时待发货订单数", "delivered": "已签收订单数", "delivery_rate": "签收率（%）",
}
STOCK = {"rank", "today", "stock_trend"}
WAREHOUSE = r"(?P<warehouse>[^、,及和与<>《》“”]{1,30}?仓(?:库)?)"
END = r"(?:分别)?(?:是多少|有多少|是什么|有哪些|是哪些|是什么样的|怎么样)?"
PATTERNS = (
    ("rank", rf"(?P<period>{TIME_PERIOD}),?{WAREHOUSE}(?:的)?缺货天数最多的(?P<limit>[1-9]\d?)个商品{END}"),
    ("today", rf"(?P<period>今天|当前|现在),?{WAREHOUSE}?(?:的)?(?:有?哪些商品缺货|缺货商品{END})"),
    ("stock_trend", rf"(?P<period>{TIME_PERIOD}),?{WAREHOUSE}(?:的)?[《“]?(?P<product>[^、,<>《》“”]{{1,100}}?)[》”]?(?:的)?(?:可售)?库存(?:数量)?(?:日)?趋势{END}"),
    ("speed", rf"(?P<period>{TIME_PERIOD}),?(?:哪个(?:销售)?渠道发货最慢|(?:各|按)(?:销售)?渠道(?:的)?平均发货时长(?:排名)?{END})"),
    ("shipping_trend", rf"(?P<period>{TIME_PERIOD}),?(?:的)?平均发货时长(?:每日|日)?趋势{END}"),
    ("sla", rf"(?P<period>{TIME_PERIOD}),?(?:各|按)(?:销售)?渠道(?:的)?(?:48小时)?按时发货率{END}"),
    ("backlog", rf"(?:(?P<period>{TIME_PERIOD})|截至今天|当前|现在)?,?(?:有多少)?(?:订单)?(?:超过|超)48小时(?:仍|还)?(?:未|没)发货(?:的)?(?:订单)?{END}"),
    ("delivery", rf"(?P<period>{TIME_PERIOD}),?(?:的)?(?:订单)?签收率{END}"),
)


def resolve_operations_task(question: str) -> dict | None:
    if not OPERATIONS_QUESTION.search(question):
        return None
    clean = compact_question(question).replace("，", ",")
    clean = re.sub(r"^(?:请问|帮我查(?:一下)?|查(?:一下)?|看看)", "", clean)
    for mode, pattern in PATTERNS:
        match = re.fullmatch(pattern, clean)
        if not match:
            continue
        values = match.groupdict()
        period = values.get("period") or "截至当前"
        if mode == "today":
            period = "今天"
        dimensions = {
            "rank": ["商品"], "today": ["商品"], "stock_trend": ["天"], "shipping_trend": ["天"],
            "speed": ["渠道"], "sla": ["渠道"], "backlog": [], "delivery": [],
        }
        task = {
            "operation_metric": mode, "metrics": [LABELS[mode]], "time_range": period,
            "dimensions": dimensions[mode], "filters": [], "comparison_time_range": "",
            "warehouse": values.get("warehouse") or "", "product": values.get("product") or "",
            "limit": int(values.get("limit") or 5),
        }
        if operations_task_supported(task):
            return task
    return {"operation_clarification": CLARIFICATION}


def operations_task_supported(task: dict) -> bool:
    mode, period, dimensions = task["operation_metric"], task["time_range"], task["dimensions"]
    if task.get("comparison_time_range") or task.get("filters"):
        return False
    if mode == "today":
        return period == "今天" and dimensions == ["商品"]
    if period == "截至当前" and mode == "backlog":
        return dimensions in ([], ["渠道"])
    if not period_bounds(period):
        return False
    if mode in ("backlog", "delivery"):
        return dimensions in ([], ["渠道"])
    return dimensions == {
        "rank": ["商品"], "stock_trend": ["天"], "shipping_trend": ["天"],
        "speed": ["渠道"], "sla": ["渠道"],
    }[mode]


def operations_sql(task: dict) -> dict[str, str]:
    """User-supplied warehouse and product names are matched after reading the rows."""
    period = task["time_range"]
    bounds = period_bounds(period)
    if task["operation_metric"] in STOCK:
        start, end = bounds
        return {
            "items": f"""
                SELECT s.warehouse, s.product_id, p.name,
                       CAST({start} AS DATE) AS window_start,
                       CAST({end} AS DATE) AS window_end, CURRENT_DATE AS observed_on
                FROM inventory_snapshots s JOIN products p ON s.product_id = p.id
                WHERE s.snapshot_date < CAST({end} AS DATE) AND s.snapshot_date <= CURRENT_DATE
                GROUP BY s.warehouse, s.product_id, p.name
            """,
            "snapshots": f"""
                SELECT s.warehouse, s.product_id, s.snapshot_date, s.available_qty
                FROM inventory_snapshots s
                WHERE s.snapshot_date >= CAST({start} AS DATE) AND s.snapshot_date < CAST({end} AS DATE)
                  AND s.snapshot_date <= CURRENT_DATE
            """,
        }
    having = ""
    if bounds:
        start, end = bounds
        having = f"HAVING MIN(p.paid_at) >= {start} AND MIN(p.paid_at) < {end}"
    return {"orders": f"""
        SELECT c.name AS channel, MIN(p.paid_at) AS paid_at, s.order_id, s.shipped_at, s.delivered_at,
               CAST(CURRENT_TIMESTAMP AS TIMESTAMP) AS observed_at
        FROM orders o JOIN channels c ON o.channel_id = c.id
        JOIN payments p ON p.order_id = o.id
        LEFT JOIN shipments s ON s.order_id = o.id
        WHERE p.status = 'success' AND p.paid_amount > 0 AND o.status <> 'cancelled'
          AND p.paid_at <= CAST(CURRENT_TIMESTAMP AS TIMESTAMP)
        GROUP BY o.id, c.name, s.order_id, s.shipped_at, s.delivered_at
        {having}
    """}
