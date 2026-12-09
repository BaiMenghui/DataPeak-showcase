"""流量漏斗、广告归因问法及只读查询计划。"""
import re

from app.agent.customer_metrics import PURCHASE_SQL
from app.agent.metric_catalog import compact_question, period_bounds

TRAFFIC_WINDOW_DAYS = 7
TRAFFIC_INPUT_LIMIT = 50_000
STEPS = ("访问", "浏览商品", "加购", "成功支付")
COLUMNS = {
    "step": "漏斗阶段", "sessions": "会话数", "step_rate": "上一步转化率（%）",
    "lost": "较上一步流失会话数", "drop_rate": "较上一步流失率（%）",
    "channel": "渠道", "visit": "访问会话", "view": "浏览会话",
    "cart": "加购会话", "paid": "成功支付会话", "conversion": "转化率（%）",
    "drop": "流失率（%）", "spend": "广告花费（元）", "attributed_paid": "归因支付金额（元）",
    "acquired": "归因新客（人）", "cac": "获客成本（元/人）", "roas": "广告投入产出比（倍）",
}
PERIOD_TOKEN = re.compile(r"上上个月|上上月|上个月|上月|上周|上星期|本月|这个月|本周|这周|(?:最近|过去|近)\d{1,3}天")
FUNNEL_INTENT = re.compile(
    r"转化漏斗|访问.{0,20}(?:成功)?支付.{0,15}(?:转化|流失)|"
    r"浏览.{0,16}(?:加购|支付).{0,12}(?:转化|流失)|"
    r"加购(?:后|到(?:成功)?支付).{0,12}(?:转化|流失)|(?:流量|渠道).{0,9}转化率"
)
MARKETING_INTENT = re.compile(r"获客成本|(?<![A-Z])CAC(?![A-Z])|ROAS|广告(?:投入产出比|花费|支出)|广告回报", re.IGNORECASE)
OUT_OF_SCOPE = re.compile(r"曝光|广告点击|点击率|投放计划|广告组|素材|归因模型|广告ROI", re.IGNORECASE)


def resolve_traffic_task(question: str) -> dict:
    text = compact_question(question)
    marketing = MARKETING_INTENT.search(question) or MARKETING_INTENT.search(text)
    funnel = FUNNEL_INTENT.search(text)
    if not (marketing or funnel) or OUT_OF_SCOPE.search(text):
        return {}
    periods = set(PERIOD_TOKEN.findall(text))
    group = bool(re.search(r"各(?:销售)?渠道|按(?:销售)?渠道|哪个渠道|渠道对比|对比渠道", text))
    starts_at = 2 if re.search(r"加购后|(?:从)?加购到", text) else (1 if re.search(r"(?:从)?浏览(?:商品)?到", text) else 0)
    end_at = 2 if re.search(r"浏览(?:商品)?到加购|访问到加购", text) else 3
    metric = "营销归因" if marketing else "流量转化漏斗"
    if marketing:
        asks_cac = bool(re.search(r"获客成本|CAC", text, re.IGNORECASE))
        asks_roas = bool(re.search(r"投入产出比|ROAS|广告回报", text, re.IGNORECASE))
        if asks_cac != asks_roas:
            metric = "获客成本" if asks_cac else "广告投入产出比"
        elif not asks_cac and re.search(r"广告花费|广告支出", text):
            metric = "广告花费"
    return {
        "traffic_metric": "marketing" if marketing else "funnel",
        "metrics": [metric], "time_range": next(iter(periods)) if len(periods) == 1 else "",
        "dimensions": ["渠道"] if group else [], "filters": [],
        "start_step": starts_at, "end_step": end_at,
        "traffic_clarification": (
            "请用一个明确统计期，并可选择按渠道比较，例如「上月各渠道的获客成本是多少」。"
            if len(periods) > 1 or re.search(r"只看|仅看|分商品|各商品|按地区", text) else ""
        ),
    }


def traffic_task_supported(task: dict) -> bool:
    dims = {"渠道" if item == "销售渠道" else item for item in task.get("dimensions", [])}
    return (
        task.get("traffic_metric") in ("funnel", "marketing")
        and dims <= {"渠道"}
        and not task.get("filters")
        and not task.get("comparison_time_range")
        and period_bounds(task.get("time_range", "")) is not None
    )


def traffic_sql(task: dict) -> dict[str, str]:
    start, end = period_bounds(task["time_range"])
    maturity = f"CURRENT_DATE - {TRAFFIC_WINDOW_DAYS}"
    statements = {
        "events": (
            "SELECT s.id AS session_id, s.user_id, c.name AS channel, s.started_at, s.order_id, "
            "e.event_type, e.occurred_at, CURRENT_DATE AS observed_end, "
            f"({start})::date AS window_start, ({end})::date AS requested_end "
            "FROM traffic_sessions s JOIN channels c ON c.id = s.channel_id "
            "LEFT JOIN traffic_events e ON e.session_id = s.id "
            f"WHERE s.started_at >= {start} AND s.started_at < {end} AND s.started_at < {maturity} "
            "ORDER BY session_id, e.occurred_at"
        ),
        "payments": PURCHASE_SQL,
    }
    if task["traffic_metric"] == "marketing":
        statements["spend"] = (
            "SELECT c.name AS channel, SUM(a.amount) AS spend, COUNT(a.spend_date) AS covered_days, "
            f"CURRENT_DATE AS observed_end, ({start})::date AS window_start, ({end})::date AS requested_end "
            "FROM channels c LEFT JOIN ad_spend a ON c.id = a.channel_id "
            f"AND a.spend_date >= {start} AND a.spend_date < {end} AND a.spend_date < {maturity} "
            "GROUP BY c.id, c.name ORDER BY channel"
        )
    return statements
