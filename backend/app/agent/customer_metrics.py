"""用户经营问法、固定购买记录查询与结果字段。"""
import re

from app.agent.metric_catalog import compact_question

BUYERS = "buyers"
SEGMENTS = "segments"
REPEAT = "repeat"
CHURN = "churn"
RETENTION = "retention"
PURCHASE_INPUT_LIMIT = 20_000

# 只由明确的用户经营任务使用。已退款订单仍代表一次历史购买。
PURCHASE_SQL = (
    "SELECT o.user_id, o.id AS order_id, p.paid_at, p.paid_amount, u.region, "
    "c.name AS channel, CURRENT_DATE AS observation_end "
    "FROM payments p JOIN orders o ON o.id = p.order_id "
    "JOIN users u ON u.id = o.user_id JOIN channels c ON c.id = o.channel_id "
    "WHERE p.status = 'success' AND p.paid_amount > 0 AND o.status <> 'cancelled' "
    "AND p.paid_at < CURRENT_DATE ORDER BY p.paid_at, p.id"
)

PERIOD = r"本月|这个月|上月|上个月|(?:最近|过去|近)\d{1,3}天"
MONTHS = r"(?:最近|过去|近)(?P<months>\d{1,2})个?月"
GROUP = r"(?:按|各)(?P<group>销售渠道|渠道|地区|区域)"
TOTAL_SUFFIX = r"(?:是多少|有多少|各是多少|分别是多少|是多少人|有多少人|变化)?"
SEGMENT_WORDS = r"(?:新老客|新客和老客|新客与老客|新客老客)"
CHURN_WORDS = r"(?:购买流失人数|购买流失用户数|流失购买用户数|购买流失客户数|购买流失)"
SEGMENT_QUERY = re.compile(
    rf"(?P<period>{PERIOD})(?:{GROUP})?(?:的)?{SEGMENT_WORDS}"
    r"(?:分别有多少人(?:贡献了?多少支付金额)?|人数和支付金额|贡献|分别是多少)?"
)
BUYER_QUERY = re.compile(
    rf"(?P<period>{PERIOD})(?:{GROUP})?(?:的)?(?:购买用户数|购买人数|付费用户数|支付用户数){TOTAL_SUFFIX}"
)
REPEAT_QUERY = re.compile(
    rf"(?P<period>{PERIOD})(?:的)?(?P<metric>复购率|复购人数|复购用户数){TOTAL_SUFFIX}"
)
REPEAT_BUYERS_QUERY = re.compile(rf"(?P<period>{PERIOD})有多少人(?:复购|再次购买)")
REPEAT_TREND = re.compile(rf"{MONTHS}(?:的|每月|按月)?复购率(?:趋势|走势|分别是多少)?")
CHURN_TREND = re.compile(rf"{MONTHS}(?:每月|的)?新增{CHURN_WORDS}(?:趋势|走势)?")
CHURN_SNAPSHOT = re.compile(
    rf"(?:截至|截止)?(?P<period>本月底|上月底|上个月底|本月末|上月末|今天)"
    rf"(?:{GROUP})?(?:的)?(?:{CHURN_WORDS}{TOTAL_SUFFIX}|(?:已)?(?:连续)?90天未购买的(?:客户|用户)(?:数|有多少人|有多少))"
)
CHURN_NEW = re.compile(
    rf"(?P<period>{PERIOD})(?:{GROUP})?(?:的)?(?:新增{CHURN_WORDS}{TOTAL_SUFFIX}"
    r"|新达到90天未购买的(?:客户|用户)(?:数|有多少人|有多少))"
)
RETENTION_QUERY = re.compile(
    rf"(?:{MONTHS}(?:的)?)?(?:新客|新买家|用户)?(?:购买)?留存(?:热力图|分析|情况|怎么样|是多少|如何)?"
)
AMBIGUOUS_CHURN = re.compile(r"(?:(?:本月|上月|最近90天)(?:的)?)?(?:客户|用户|购买)?流失(?:量|率|人数|用户数|客户数)?(?:是多少|有多少)?")
LABELS = {
    BUYERS: "购买用户数", SEGMENTS: "新老客人数和支付金额",
    REPEAT: "复购率", CHURN: "购买流失", RETENTION: "购买留存",
}
COLUMNS = {
    "dimension": "分组", "month": "统计月", "buyer_count": "购买用户数（人）",
    "new_customers": "新客（人）", "returning_customers": "老客（人）",
    "new_paid": "新客支付金额（元）", "returning_paid": "老客支付金额（元）",
    "repeat_count": "复购用户数（人）", "repeat_rate": "复购率（%）",
    "churned": "购买流失（人）", "cohort": "首次购买月", "month_offset": "购买后月数",
    "cohort_size": "首购客户数（人）", "returned_users": "再次购买（人）", "retention_rate": "留存率（%）",
}


def resolve_customer_task(question: str) -> dict:
    text = re.sub(r"[，,、]", "", compact_question(question))
    for kind, mode, pattern in (
        (SEGMENTS, "single", SEGMENT_QUERY),
        (BUYERS, "single", BUYER_QUERY),
        (REPEAT, "trend", REPEAT_TREND),
        (REPEAT, "single", REPEAT_QUERY),
        (REPEAT, "single", REPEAT_BUYERS_QUERY),
        (CHURN, "trend", CHURN_TREND),
        (CHURN, "snapshot", CHURN_SNAPSHOT),
        (CHURN, "new", CHURN_NEW),
        (RETENTION, "cohort", RETENTION_QUERY),
    ):
        match = pattern.fullmatch(text)
        if not match:
            continue
        parts = match.groupdict()
        months = int(parts.get("months") or 6)
        group = {"销售渠道": "渠道", "区域": "地区"}.get(parts.get("group"), parts.get("group"))
        period = parts.get("period") or f"最近{months}个月"
        wants_count = pattern == REPEAT_BUYERS_QUERY or parts.get("metric") in ("复购人数", "复购用户数")
        metric = "复购人数" if wants_count else LABELS[kind]
        if kind == CHURN:
            metric = "购买流失存量" if mode == "snapshot" else "新增购买流失"
        task = {
            "customer_metric": kind, "customer_mode": mode, "months": months,
            "metrics": [metric], "dimensions": [group] if group else [],
            "time_range": period, "filters": [],
        }
        if not customer_task_supported(task):
            return {**task, "customer_clarification": "请使用最近 1–12 个月，或指定本月、上月或最近 1–366 天。"}
        return task
    return {}


def customer_column_labels(task: dict) -> dict[str, str]:
    if not task.get("customer_metric"):
        return {}
    dimensions = task.get("dimensions") or ["分组"]
    labels = {**COLUMNS, "dimension": dimensions[0]}
    if task["customer_metric"] == CHURN:
        labels["churned"] = f"{task['metrics'][0]}（人）"
    return labels


def customer_task_supported(task: dict) -> bool:
    """明确支持的边界，超出时保留统一口径并返回澄清。"""
    kind, mode = task.get("customer_metric"), task.get("customer_mode")
    dims = task.get("dimensions", [])
    if kind not in LABELS or task.get("filters") or task.get("comparison_time_range"):
        return False
    if dims and (len(dims) != 1 or dims[0] not in ("地区", "区域", "渠道", "销售渠道") or kind in (REPEAT, RETENTION) or mode == "trend"):
        return False
    if mode in ("trend", "cohort"):
        return 1 <= task["months"] <= 12 and task["time_range"] == f"最近{task['months']}个月"
    period = task.get("time_range", "")
    if mode == "snapshot":
        return period in ("本月底", "上月底", "上个月底", "本月末", "上月末", "今天")
    if period in ("本月", "这个月", "上月", "上个月", "本周", "这周", "上周", "上星期", "昨天", "前天"):
        return True
    days = re.fullmatch(r"(?:最近|过去|近)(\d{1,3})天", period)
    return days is not None and 1 <= int(days[1]) <= 366
