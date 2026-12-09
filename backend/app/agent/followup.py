"""对明确的短追问做字段级更新，歧义交给澄清。"""
import re
from typing import NamedTuple

from app.agent.metric_catalog import (
    ALIASES, METRIC, METRICS, RANK_COUNT, RECENT_REPORT_PERIOD, REGION_PATTERN, compact_question, rank_count,
)


class Followup(NamedTuple):
    field: str
    value: str


TIME_PERIOD = r"(?:上上[周月]|(?:上|这|本|下)(?:个)?(?:周|星期|月|季度|季|年)|今天|昨天|前天|(?:最近|过去|近)\d+(?:个)?(?:天|周|月|季度|年)|全部时间)"
DIMENSION = r"地区|区域|省份|城市|商品类别|类别|品类|商品|品牌|销售渠道|渠道|天|周|月"
CHART_TYPES = {"柱状图": "bar", "条形图": "horizontal_bar", "分组柱状图": "grouped_bar",
               "折线图": "line", "饼图": "pie", "环形图": "pie", "瀑布图": "waterfall", "热力图": "heatmap",
               "漏斗图": "funnel"}
FOLLOWUP_PATTERNS = (
    ("comparison_time_range", rf"(?:和|与|跟)(?P<value>{TIME_PERIOD})(?:做个)?(?:比较|对比)"),
    ("time_range", rf"(?:那|改成|换成)?(?P<value>{TIME_PERIOD}|{RECENT_REPORT_PERIOD})"),
    ("dimensions", rf"按(?P<value>{DIMENSION})(?:拆分|分组|拆开(?:看)?|看)?"),
    ("filters", rf"只看(?P<value>{REGION_PATTERN})(?:地区)?"),
    ("clear_region", r"(?:去掉|取消|清除)(?P<value>地区|区域)(?:筛选|限制|条件)"),
    ("limit", rf"(?:只看|取|改成|改为)?前(?P<value>{RANK_COUNT})(?:名|个|位)?"),
    ("chart_type", rf"(?:再|也)?(?:画|换|改|切换)成(?P<value>{'|'.join(CHART_TYPES)})"),
)
RANK_METRIC = re.compile(rf"(?:改成|改用|换成|换用)?按(?P<value>{METRIC})(?:重新|从高到低)?排(?:序|名)?")
RANK_FIELDS = {"time_range", "comparison_time_range", "filters", "clear_region", "limit", "metric_id"}
AMBIGUOUS_REFERENCE = re.compile(r"^(?:继续(?:分析)?|再看看)?(?:刚才|上一次|上一轮|排名第[一二三四五\d])")
NEW_TOPIC = re.compile(r"^(?:换个问题|换个话题|另一个问题)[，,：:\s]*")
BARE_METRIC = re.compile(
    rf"(?:那|只看|查(?:一下)?|看看)?(?P<metric>{METRIC})(?:是?多少|怎么样|如何)?(?:呢|吧)?$",
    re.IGNORECASE,
)
WRITE_OBJECT = r"订单|客户|用户|退款|支付|商品|广告花费|广告支出|流量会话|流量事件|访问记录|库存快照|履约记录|发货记录|库存"
WRITE_REQUEST = re.compile(
    r"(?:^|然后|接着|顺便|并且|同时|再|[，,；;])\s*(?:请|帮我|直接|把|将)*\s*"
    rf"(?:删除|清空|更新|修改)(?:所有|全部|这些|这批|已取消的)?(?:{WRITE_OBJECT})"
    r"(?:记录|数据|表)?(?:[。！!？?，,；;]|$)"
    r"|(?:^|然后|接着|顺便|并且|同时|再|[，,；;])\s*(?:请|帮我|直接)*\s*"
    rf"(?:把|将)[^，,；;]{{0,24}}(?:{WRITE_OBJECT})"
    r"(?:记录|数据)?(?:全部|都)?(?:改成|改为|标记为|删除|清空)"
)


def parse_followup(question: str) -> Followup | None:
    text = compact_question(question).rstrip("呢吧")
    for field, pattern in FOLLOWUP_PATTERNS:
        match = re.fullmatch(pattern, text)
        if match:
            return Followup(field, match["value"])
    return None


def parse_ranking_refinements(question: str) -> list[Followup]:
    compact = compact_question(question)
    text = re.sub(r"^(?:同样条件|保持其他条件)[，,]?", "", compact)
    parts = re.split(r"[，,；;]", text)
    changes = []
    for part in parts:
        metric = RANK_METRIC.fullmatch(part.rstrip("呢吧"))
        change = Followup("metric_id", ALIASES[metric["value"]]) if metric else parse_followup(part)
        if change is None or change.field not in RANK_FIELDS:
            return []
        changes.append(change)
    return changes if text != compact or len(changes) > 1 or changes[0].field == "metric_id" else []


def apply_followup(previous: dict, followup: Followup) -> dict:
    """只改变本轮命中的字段，保留其余已验证条件。"""
    field, value = followup
    task = dict(previous)
    if field == "dimensions":
        task[field] = list(dict.fromkeys([*task.get(field, []), value]))
    elif field in ("filters", "clear_region"):
        conditions = task.get("filters", [])
        task["filters"] = [
            item for item in conditions if not re.match(r"^(?:用户)?(?:地区|区域)\s*[:：=]", item)
        ]
        if field == "filters":
            task["filters"].append(f"地区={value}")
    elif field == "limit":
        task[field] = rank_count(value)
    elif field == "metric_id":
        task[field] = value
        task["metrics"] = [METRICS[value].label]
    else:
        task[field] = value
    return task
