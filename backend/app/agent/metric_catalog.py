"""第 7.1 批指标与可直接执行的查询计划。"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Metric:
    label: str
    unit: str
    formula: str
    source: str
    time_field: str
    dimensions: tuple[str, ...] = ()
    condition: str = ""


ORDERS = "orders o"
ITEMS = "orders o JOIN order_items i ON i.order_id = o.id"
VALID = "o.status IN ('completed', 'pending')"
REFUNDS = (
    "refunds r JOIN order_items i ON i.order_id = r.order_id "
    "AND (r.order_item_id IS NULL OR r.order_item_id = i.id)"
)
NET_LINE = "i.quantity * i.unit_price - i.discount_amount"
REFUND_ALLOCATION = (
    "SUM(CASE WHEN r.order_item_id IS NOT NULL THEN r.refund_amount ELSE "
    f"COALESCE(r.refund_amount * ({NET_LINE}) / NULLIF(("
    "SELECT SUM(t.quantity * t.unit_price - t.discount_amount) "
    "FROM order_items t WHERE t.order_id = r.order_id), 0), "
    "r.refund_amount / NULLIF((SELECT COUNT(t.id) FROM order_items t WHERE t.order_id = r.order_id), 0)) END)"
)
ORDER_DIMENSIONS = ("地区", "渠道")
REGIONS = ("华东", "华南", "华北", "华中", "西南", "西北", "东北")
REGION_FILTERS = {f"地区={region}": region for region in REGIONS}
REGION_PATTERN = "|".join(REGIONS)
RANK_COUNT = r"[0-9]{1,3}|[一二三四五六七八九]?十[一二三四五六七八九]?|[一二三四五六七八九]"
ITEM_DIMENSIONS = ("商品",)
METRICS = {
    "gmv": Metric("GMV", "元", "SUM(i.quantity * i.unit_price)", ITEMS, "o.order_time", (*ORDER_DIMENSIONS, *ITEM_DIMENSIONS), VALID),
    "units_sold": Metric("销量", "件", "SUM(i.quantity)", ITEMS, "o.order_time", (*ORDER_DIMENSIONS, *ITEM_DIMENSIONS), VALID),
    "orders": Metric("订单量", "笔", "COUNT(DISTINCT o.id)", ORDERS, "o.order_time", ORDER_DIMENSIONS, VALID),
    "cancel_rate": Metric("取消率", "%", "100.0 * COUNT(CASE WHEN o.status = 'cancelled' THEN o.id END) / NULLIF(COUNT(o.id), 0)", ORDERS, "o.order_time", ORDER_DIMENSIONS),
    "aov": Metric("客单价", "元/笔", "SUM(i.quantity * i.unit_price) / NULLIF(COUNT(DISTINCT o.id), 0)", ITEMS, "o.order_time", ORDER_DIMENSIONS, VALID),
    "paid_amount": Metric("成功支付金额", "元", "SUM(p.paid_amount)", "payments p JOIN orders o ON o.id = p.order_id", "p.paid_at", ORDER_DIMENSIONS, "p.status = 'success'"),
    "refund_amount": Metric("退款金额", "元", "SUM(r.refund_amount)", "refunds r", "r.refund_time", ITEM_DIMENSIONS, "r.status = 'success'"),
    "refund_amount_rate": Metric("金额退款率", "%", "", "", "r.refund_time / p.paid_at"),
    "refund_order_rate": Metric("订单退款率", "%", "", "", "o.order_time"),
}
ALIASES = {
    "GMV": "gmv", "销售额": "gmv", "成交额": "gmv", "成交总额": "gmv",
    "销量": "units_sold", "销售量": "units_sold", "商品销量": "units_sold",
    "订单量": "orders", "订单数": "orders", "取消率": "cancel_rate", "客单价": "aov",
    "支付金额": "paid_amount", "成功支付金额": "paid_amount", "退款金额": "refund_amount",
    "金额退款率": "refund_amount_rate", "订单退款率": "refund_order_rate",
}
DIMENSIONS = {
    "地区": ("users u ON u.id = o.user_id", "u.region", "u.region"),
    "渠道": ("channels c ON c.id = o.channel_id", "c.name", "c.id, c.name"),
    "商品": ("products p ON p.id = i.product_id", "p.name", "p.id, p.name"),
}
PERIOD = r"本月|这个月|上月|上个月|(?:最近|过去|近)\d{1,3}天"
METRIC = "|".join(sorted(ALIASES, key=len, reverse=True))
TAIL = r"(?:分别)?(?:是多少|有多少|是什么|有哪些|是哪些)?"
FUNNEL = re.compile(r"转化漏斗|(?:浏览|访问).{0,18}(?:支付|下单).{0,8}(?:转化|比例)|(?:加购|浏览|访问)转化率")
AMBIGUOUS_REFUND = re.compile(rf"(?P<period>{PERIOD})?(?:的)?退款率{TAIL}")
CONTRIBUTION = re.compile(
    r"(?P<period>本月|这个月|上月|上个月)(?:的)?(?P<metric>GMV|销售额)"
    r"(?:较(?P<compare>上上月|上上个月|上月|上个月))?"
    r"(?:下降|下滑|增长|变化)(?:了?多少)?[，,]?(?:主要)?(?:来自|由)(?:哪些|哪个)(?:销售)?渠道(?:贡献)?"
)
RANKING = re.compile(
    rf"(?P<period>{PERIOD}|进\d{{1,3}}天)(?:的)?(?:(?P<region>{REGION_PATTERN})(?:地区)?(?:的)?)?"
    rf"(?P<metric>{METRIC})(?:最高|最多)(?:的)?"
    rf"(?:(?P<limit>{RANK_COUNT})个)?(?P<dimension>商品|产品|地区|渠道){TAIL}"
)
TOP_RANKING = re.compile(
    rf"(?P<period>{PERIOD})(?:的)?(?:(?P<region>{REGION_PATTERN})(?:地区)?(?:的)?)?"
    rf"(?P<metric>{METRIC})(?:排)?前(?P<limit>{RANK_COUNT})(?:名|位|个)?(?:的)?"
    rf"(?P<dimension>商品|产品|地区|渠道){TAIL}"
)
COMPARISON = re.compile(rf"各(?P<dimension>地区|渠道|商品)(?P<period>{PERIOD})(?:和|与)(?P<compare>{PERIOD})(?:的)?(?P<metric>{METRIC}){TAIL}")
TOTAL = re.compile(rf"(?P<period>{PERIOD})(?:的)?(?P<metric>{METRIC}){TAIL}")
DAILY_REPORT = "daily_report"
PERIOD_REPORT = "period_report"
DAILY_METRICS = ("orders", "gmv", "paid_amount", "refund_amount")
DAILY_PERIODS = {"今天": "今天", "今日": "今天", "昨天": "昨天", "昨日": "昨天", "前天": "前天"}
RECENT_REPORT_PERIOD = rf"(?:前|最近|过去|近)(?:{RANK_COUNT})天"
_DAILY_REQUEST = re.compile(
    r"(?:请|帮我|给我|生成|查看|看看|看一下)*"
    rf"(?:(?P<day>{'|'.join(DAILY_PERIODS)}|{RECENT_REPORT_PERIOD})(?:的)?"
    r"(?:经营日报|日报表?|(?:经营)?数据(?:日报|汇报|情况)?|经营汇报)|(?:经营|数据)?日报)"
)
_PERIOD_REQUEST = re.compile(
    r"(?:请|帮我|给我|生成|查看|看看|看一下)*"
    r"(?:(?P<period>本周|这周|本月|这个月)(?:的)?"
    r"(?:经营汇报|(?:经营)?数据汇报|(?:经营)?报告|经营周报|经营月报|周报|月报)"
    r"|(?:经营)?(?P<kind>周报|月报))"
)


def period_bounds(period: str) -> tuple[str, str] | None:
    month = "DATE_TRUNC('month', CURRENT_DATE)"
    if period in ("本月", "这个月"):
        return month, f"{month} + INTERVAL '1 month'"
    if period in ("上月", "上个月"):
        return f"{month} - INTERVAL '1 month'", month
    if period in ("上上月", "上上个月"):
        return f"{month} - INTERVAL '2 months'", f"{month} - INTERVAL '1 month'"
    if period in ("本周", "这周", "上周", "上星期"):
        week = "DATE_TRUNC('week', CURRENT_DATE)"
        return (f"{week} - INTERVAL '1 week'", week) if period.startswith("上") else (week, f"{week} + INTERVAL '1 week'")
    if period in ("今天", "昨天", "前天"):
        offset = ("今天", "昨天", "前天").index(period)
        return f"CURRENT_DATE - {offset}", f"CURRENT_DATE - {offset} + 1"
    match = re.fullmatch(r"(?:最近|过去|近)(\d{1,3})天", period)
    if match and 1 <= (days := int(match[1])) <= 366:
        return f"CURRENT_DATE - {days}", "CURRENT_DATE"
    return None


def compact_question(question: str) -> str:
    return re.sub(r"\s+", "", question).rstrip("。？！?!")


def rank_count(value: str) -> int:
    if value.isascii():
        return int(value)
    digits = "〇一二三四五六七八九"
    tens, separator, ones = value.partition("十")
    if separator:
        return 10 * (digits.index(tens) if tens else 1) + (digits.index(ones) if ones else 0)
    return digits.index(tens)


def normalize_report_period(period: str) -> str:
    if period in DAILY_PERIODS:
        return DAILY_PERIODS[period]
    match = re.fullmatch(rf"(?:前|最近|过去|近)({RANK_COUNT})天", period)
    if match and 1 <= (days := rank_count(match[1])) <= 366:
        return f"最近{days}天"
    return period


def catalog_column_labels(task: dict) -> dict[str, str]:
    if task.get("analysis_kind") == DAILY_REPORT:
        dates = {"report_date": "统计日期"} if task["time_range"] in DAILY_PERIODS.values() else {
            "report_date": "统计起日", "report_end": "统计结束日（不含）",
        }
        return {**dates, **{
            key: f"{METRICS[key].label}（{METRICS[key].unit}）" for key in DAILY_METRICS
        }}
    if task.get("analysis_kind") == PERIOD_REPORT:
        labels = {"report_date": "本期起日", "report_end": "本期结束日（不含）",
                  "prior_date": "对比期起日", "prior_end": "对比期结束日（不含）"}
        for key in DAILY_METRICS:
            metric = METRICS[key]
            labels[f"{key}_current"] = f"{task['time_range']} {metric.label}（{metric.unit}）"
            labels[f"{key}_comparison"] = f"{task['comparison_time_range']} {metric.label}（{metric.unit}）"
        return labels
    metric = METRICS.get(task.get("metric_id"))
    if not metric:
        return {}
    labels = {
        "dimension" if index == 1 else f"dimension_{index}": name
        for index, name in enumerate(task.get("dimensions", []), 1)
    }
    metric_name = f"{metric.label}（{metric.unit}）"
    labels["metric_value"] = metric_name
    labels["metric_current"] = f"{task.get('time_range') or '本期'} {metric_name}"
    labels["metric_comparison"] = f"{task.get('comparison_time_range') or '对比期'} {metric_name}"
    return labels


def resolve_daily_report(question: str) -> dict:
    match = _DAILY_REQUEST.fullmatch(compact_question(question))
    if match is None:
        return {}
    period = normalize_report_period(match["day"] or "昨天")
    if not period_bounds(period):
        return {}
    return {
        "analysis_kind": DAILY_REPORT,
        "metrics": [METRICS[key].label for key in DAILY_METRICS],
        "dimensions": [], "filters": [],
        "time_range": period,
    }


def period_report_task(period: str) -> dict:
    return {
        "analysis_kind": PERIOD_REPORT, "time_range": period,
        "comparison_time_range": "上周同期" if period == "本周" else "上月同期",
        "metrics": [METRICS[key].label for key in DAILY_METRICS],
        "dimensions": [], "filters": [],
    }


def resolve_period_report(question: str) -> dict:
    match = _PERIOD_REQUEST.fullmatch(compact_question(question))
    if match is None:
        return {}
    weekly = match["period"] in ("本周", "这周") or match["kind"] == "周报"
    return period_report_task("本周" if weekly else "本月")


def _report_columns(bounds: tuple[str, str], suffix: str = "") -> list[str]:
    return [
        f"COALESCE(({catalog_sql({'metric_id': key}, selected_bounds=bounds)}), 0) AS {key}{suffix}"
        for key in DAILY_METRICS
    ]


def daily_report_sql(task: dict) -> str | None:
    period = task["time_range"]
    bounds = period_bounds(period)
    if bounds is None or (period not in DAILY_PERIODS.values() and not period.startswith("最近")):
        return None
    dates = [f"{bounds[0]} AS report_date"]
    if period not in DAILY_PERIODS.values():
        dates.append(f"{bounds[1]} AS report_end")
    return "SELECT " + ", ".join([*dates, *_report_columns(bounds)])


def period_report_sql(task: dict) -> str | None:
    period = task["time_range"]
    if period not in ("本周", "本月"):
        return None
    base, _ = period_bounds(period)
    interval = "1 week" if period == "本周" else "1 month"
    start = f"CAST({base} AS DATE)"
    prior_start = f"CAST({base} - INTERVAL '{interval}' AS DATE)"
    available = f"(CURRENT_DATE - {start})"
    prior_days = f"({start} - {prior_start})"
    # Match elapsed complete days, also when the preceding month was shorter.
    days = f"(CASE WHEN {available} < {prior_days} THEN {available} ELSE {prior_days} END)"
    end, prior_end = f"{start} + {days}", f"{prior_start} + {days}"
    return "SELECT " + ", ".join([
        f"{start} AS report_date", f"{end} AS report_end",
        f"{prior_start} AS prior_date", f"{prior_end} AS prior_end",
        *_report_columns((start, end), "_current"),
        *_report_columns((prior_start, prior_end), "_comparison"),
    ])


def resolve_catalog_task(question: str) -> dict:
    """只匹配条件完整的明确问法，其他表达交给常规 Router。"""
    text = compact_question(question)
    for kind, pattern in (
        ("contribution", CONTRIBUTION), ("ranking", RANKING), ("ranking", TOP_RANKING),
        ("comparison", COMPARISON), ("total", TOTAL),
    ):
        match = pattern.fullmatch(text)
        if not match:
            continue
        parts = match.groupdict()
        metric_id = ALIASES[parts["metric"]]
        dimension = "渠道" if kind == "contribution" else parts.get("dimension")
        if dimension == "产品":
            dimension = "商品"
        comparison = parts.get("compare")
        if kind == "contribution" and not comparison:
            comparison = "上上月" if parts["period"] in ("上月", "上个月") else "上月"
        task = {
            "metric_id": metric_id, "metrics": [METRICS[metric_id].label],
            "dimensions": [dimension] if dimension else [],
            "filters": [f"地区={parts['region']}"] if parts.get("region") else [],
            "time_range": re.sub(r"^进(?=\d)", "近", parts["period"]), "analysis_kind": kind,
        }
        if comparison:
            task["comparison_time_range"] = comparison
        if "limit" in parts:
            task["limit"] = rank_count(parts["limit"] or "1")
        if catalog_sql(task):
            return task
    return {}


def _where(field: str, bounds: tuple[str, str]) -> str:
    return f"{field} >= {bounds[0]} AND {field} < {bounds[1]}"


def catalog_sql(task: dict, *, selected_bounds: tuple[str, str] | None = None) -> str | None:
    """仅从目录中选择 SQL 片段，使用与 NL2SQL 相同的校验和执行器。"""
    metric = METRICS.get(task.get("metric_id"))
    bounds = selected_bounds or period_bounds(task.get("time_range", ""))
    dims = list(dict.fromkeys(
        {"区域": "地区", "销售渠道": "渠道"}.get(name, name) for name in task.get("dimensions", [])
    ))
    kind = task.get("analysis_kind")
    filters = task.get("filters") or []
    region = REGION_FILTERS.get(filters[0]) if len(filters) == 1 and isinstance(filters[0], str) else None
    if metric is None or bounds is None or (filters and not region):
        return None
    if not dims and kind in ("ranking", "contribution", "comparison"):
        return None
    if any(dimension not in metric.dimensions for dimension in dims):
        return None
    if task.get("metric_id") == "refund_amount_rate":
        if region or task.get("comparison_time_range"):
            return None
        return (
            "SELECT 100.0 * (SELECT COALESCE(SUM(r.refund_amount), 0) FROM refunds r "
            f"WHERE r.status = 'success' AND {_where('r.refund_time', bounds)}) / "
            "NULLIF((SELECT SUM(p.paid_amount) FROM payments p "
            f"WHERE p.status = 'success' AND {_where('p.paid_at', bounds)}), 0) AS metric_value"
        )
    if task.get("metric_id") == "refund_order_rate":
        if region or task.get("comparison_time_range"):
            return None
        period = _where("o.order_time", bounds)
        return (
            "SELECT 100.0 * (SELECT COUNT(DISTINCT o.id) FROM orders o "
            f"JOIN refunds r ON r.order_id = o.id WHERE r.status = 'success' AND {VALID} AND {period}) / "
            f"NULLIF(COUNT(DISTINCT CASE WHEN {VALID} THEN o.id END), 0) AS metric_value "
            f"FROM {ORDERS} WHERE {period}"
        )

    condition = _where(metric.time_field, bounds)
    source = metric.source
    dimension_sql = group_sql = ""
    formula = metric.formula
    if dims:
        if source == "refunds r":
            source = REFUNDS
            formula = REFUND_ALLOCATION
        dimensions = [DIMENSIONS[name] for name in dims]
        source += "".join(f" JOIN {join}" for join, _, _ in dimensions)
        dimension_sql = "".join(
            f"{column} AS {'dimension' if index == 1 else f'dimension_{index}'}, "
            for index, (_, column, _) in enumerate(dimensions, 1)
        )
        group_sql = " GROUP BY " + ", ".join(group for _, _, group in dimensions)

    comparison = task.get("comparison_time_range")
    having = ""
    if comparison:
        prior = period_bounds(comparison)
        if prior is None or bounds == prior or task["metric_id"] not in ("gmv", "units_sold", "orders"):
            return None
        prior_condition = _where(metric.time_field, prior)
        expression = {"gmv": "i.quantity * i.unit_price", "units_sold": "i.quantity", "orders": "o.id"}[task["metric_id"]]
        aggregate = "COUNT(DISTINCT " if task["metric_id"] == "orders" else "SUM("
        select = (
            f"{aggregate}CASE WHEN {condition} THEN {expression} END) AS metric_current, "
            f"{aggregate}CASE WHEN {prior_condition} THEN {expression} END) AS metric_comparison"
        )
        if kind == "ranking":
            having = f" HAVING COUNT(CASE WHEN {condition} THEN 1 END) > 0"
        condition = f"(({condition}) OR ({prior_condition}))"
    else:
        select = f"{formula} AS metric_value"
    if metric.condition:
        condition += f" AND {metric.condition}"
    if region:
        if metric.source == "refunds r":
            source += " JOIN orders o ON o.id = r.order_id"
        if "地区" not in dims:
            source += f" JOIN {DIMENSIONS['地区'][0]}"
        condition += f" AND u.region = '{region}'"
    order = ""
    if kind == "ranking":
        limit = task.get("limit")
        if type(limit) is not int or not 1 <= limit <= 50:
            return None
        rank_column = "metric_current" if comparison else "metric_value"
        order = f" ORDER BY {rank_column} DESC NULLS LAST, dimension ASC LIMIT {limit}"
    elif dims:
        order = " ORDER BY dimension"
    return f"SELECT {dimension_sql}{select} FROM {source} WHERE {condition}{group_sql}{having}{order}"
