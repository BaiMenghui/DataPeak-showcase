"""Business-facing definitions backed by the existing DataPeak metric and data catalog."""
from dataclasses import dataclass
import re

from app.agent.metric_catalog import ALIASES, METRICS, compact_question
from app.agent.traffic_metrics import TRAFFIC_WINDOW_DAYS


@dataclass(frozen=True)
class HelpEntry:
    title: str
    sections: tuple[tuple[str, str], ...]
    example: str


def _metric(title: str, formula: str, note: str, example: str) -> HelpEntry:
    return HelpEntry(title, (("计算口径", formula), ("时间与边界", note)), example)


def _sales(key: str, formula: str, note: str, example: str) -> HelpEntry:
    metric = METRICS[key]
    return _metric(f"{metric.label}（{metric.unit}）", formula, note, example)


_METRIC_HELP = {
    "gmv": _sales(
        "gmv",
        "对有效订单明细的商品数量 × 单价求和。",
        "按下单时间统计，有效订单包括已完成和待处理，排除取消和整单退款。本口径不扣明细折扣。",
        "最近30天GMV是多少？",
    ),
    "units_sold": _sales(
        "units_sold",
        "把有效订单明细中的商品件数相加。",
        "按下单时间统计。同一订单购买多件商品时，全部件数计入销量。",
        "最近30天销量是多少？",
    ),
    "orders": _sales(
        "orders",
        "按订单编号对有效订单去重计数。",
        "按下单时间统计，排除取消和整单退款。一笔订单包含多个明细时仍计一笔。",
        "各地区本月和上月的订单量分别是多少？",
    ),
    "cancel_rate": _sales(
        "cancel_rate",
        "统计期内取消订单数 ÷ 同期创建的订单总数 × 100%。",
        "分子、分母均按下单时间归属。总订单数为零时不计算百分比。",
        "本月取消率是多少？",
    ),
    "aov": _sales(
        "aov",
        "GMV ÷ 去重后的有效订单数。",
        "分子、分母使用同一统计期和有效订单范围。",
        "最近30天客单价是多少？",
    ),
    "paid_amount": _sales(
        "paid_amount",
        "汇总状态为成功的支付记录金额。",
        "按支付成功时间归属，未扣除后续退款。",
        "上月成功支付金额是多少？",
    ),
    "refund_amount": _sales(
        "refund_amount",
        "汇总成功退款的金额。",
        "按退款发生时间统计。商品退款排名中，整单退款按折后明细金额占比分摊。折后合计为零时均摊。",
        "最近30天退款金额最高的10个商品是什么？",
    ),
    "refund_amount_rate": _sales(
        "refund_amount_rate",
        "同期成功退款金额 ÷ 同期成功支付金额 × 100%。",
        "退款和支付分别按各自发生时间归属。成功支付金额缺失或为零时留空。",
        "上月金额退款率是多少？",
    ),
    "refund_order_rate": _sales(
        "refund_order_rate",
        "统计期内发生成功退款的有效订单数 ÷ 同期有效订单数 × 100%。",
        "按下单时间选取有效订单并去重。整单退款状态按有效订单口径排除。",
        "最近30天订单退款率是多少？",
    ),
    "refund_rate": HelpEntry("退款率的两种口径", (
        ("金额退款率", "同期成功退款金额 ÷ 同期成功支付金额。"),
        ("订单退款率", "发生成功退款的有效订单数 ÷ 同期有效订单数，按下单时间选订单。"),
    ), "上月金额退款率是多少？"),
    "gmv_vs_payment": HelpEntry("GMV 与支付金额", (
        ("GMV", "按下单时间汇总有效订单明细的商品数量 × 单价。"),
        ("支付金额", "按支付成功时间汇总实际成功支付记录金额。两项的统计时间和订单范围可以不同。"),
    ), "上月成功支付金额是多少？"),
    "buyers": _metric(
        "购买用户数",
        "对统计期内有有效支付的用户去重。",
        "有效支付为成功且金额大于零，排除取消订单。按渠道分组时，各组独立去重。",
        "本月购买用户数是多少？",
    ),
    "segments": _metric(
        "新客与老客",
        "在可见历史中的首次有效支付落在统计期内，计为新客。统计期内有购买且首购更早，计为老客。",
        "按渠道分组时，各组独立去重，整体人数重新跨渠道去重。",
        "本月各渠道的新客和老客分别有多少人，贡献了多少支付金额？",
    ),
    "repeat_rate": _metric(
        "复购率",
        "同期至少购买两笔不同订单的用户数 ÷ 同期购买用户数 × 100%。",
        "按有效支付统计，分次支付同一订单仍只算一笔。分母为零时留空。",
        "最近6个月复购率趋势",
    ),
    "repeat_count": _metric(
        "复购人数",
        "统计期内至少有两笔不同订单发生有效支付的去重用户数。",
        "分次支付同一订单仍只算一笔，排除取消订单。",
        "上月有多少人复购？",
    ),
    "churn": _metric(
        "购买流失",
        "流失存量统计截至指定日已连续至少 90 天未购买的历史买家。新增流失统计在所选期间新达到 90 天阈值的买家。",
        "按每笔订单首次有效支付判断购买。这里统计的是去重用户数。",
        "截至上月底各地区购买流失用户数是多少？",
    ),
    "retention": _metric(
        "购买留存率",
        "首购后第 N 个自然月再次购买的去重人数 ÷ 首购月批次人数 × 100%。",
        "按可见历史首次购买月分批。尚未完整观察的月份留空。",
        "最近6个月新客购买留存热力图",
    ),
    "funnel": _metric(
        "漏斗转化率",
        "到达目标步骤的会话数 ÷ 到达所问起始步骤的会话数 × 100%。",
        f"步骤依次为访问、浏览、加购和成功支付。每个会话每步最多计一次，仅纳入观察满 {TRAFFIC_WINDOW_DAYS} 天的会话。",
        "上月从访问到支付的转化率是多少？哪一步流失最多？",
    ),
    "drop": _metric(
        "漏斗流失率",
        "分子为未从起始步骤走到目标步骤的会话数，分母为到达该起始步骤的会话数。逐步漏斗用上一步会话数作分母。",
        "以会话为单位。购买流失是连续未购买的用户人数，使用另一套口径。",
        "上月哪个渠道加购后流失最严重？",
    ),
    "cac": _metric(
        "获客成本（CAC）",
        "广告花费 ÷ 归因新客人数。",
        "按可见历史首笔有效支付归属会话，去重统计新客。广告花费覆盖不足或新客数为零时留空。",
        "上月各渠道的获客成本和广告投入产出比是多少？",
    ),
    "roas": _metric(
        "广告投入产出比（ROAS）",
        "归因支付金额 ÷ 广告花费，以倍数展示。",
        "仅统计满足漏斗归因条件的支付。没有可用流量、广告花费缺失或为零时留空。",
        "上月ROAS是多少？",
    ),
    "spend": _metric(
        "广告花费",
        "按日期和渠道汇总广告支出。",
        "营销统计沿用已完成观察的会话窗口。广告花费按日覆盖不足时，相应渠道金额留空。",
        "上月各渠道的广告花费是多少？",
    ),
    "stock": _metric(
        "可售库存",
        "取仓库和商品在某日快照记录的可售件数。",
        "快照缺失表示当天库存未知，折线图在缺失日期留空。",
        "最近30天华东仓智能手机可售库存趋势",
    ),
    "stockout": _metric(
        "缺货天数",
        "某仓某商品的日快照中，可售库存为零的自然日数。",
        "缺快照的日期单独统计，全期缺快照的商品不参加缺货排名。",
        "过去30天，华东仓缺货天数最多的5个商品是什么？",
    ),
    "shipping": _metric(
        "平均发货时长",
        "已发货订单从首次成功正额支付到发货的平均小时数。",
        "按首次有效支付时间归属，排除取消订单及缺少有效履约记录的订单。",
        "最近30天哪个渠道发货最慢？",
    ),
    "sla": _metric(
        "48 小时按时发货率",
        "已到发货时限且在 48 小时内发货的已跟踪订单数 ÷ 已到时限且可判定的已跟踪订单数。",
        "从首次成功正额支付计时。恰好 48 小时发货计为按时，超过时限仍未发货计入超时。",
        "最近30天各渠道的48小时按时发货率是多少？",
    ),
    "backlog": _metric(
        "超 48 小时待发货订单数",
        "已跟踪、距首次成功正额支付严格超过 48 小时且仍未发货的订单数。",
        "缺少履约记录表示状态未知，单独统计。",
        "有多少订单超过48小时还没发货？",
    ),
    "delivery": _metric(
        "签收率",
        "截至查询时点已签收订单数 ÷ 已发货订单数 × 100%。",
        "已经发货但尚未签收的订单仍在分母内。订单是当前统计粒度。",
        "最近30天订单签收率是多少？",
    ),
}
_TOPICS = {
    "coverage": HelpEntry("演示数据覆盖", (
        ("业务主题", "内置演示库覆盖销售与售后、用户经营、流量与营销、库存与履约。"),
        ("时间范围", "内置样例的订单历史约为 12 个月。各主题的实际日期和记录完整度以具体查询为准。"),
    ), "最近30天GMV是多少？"),
    "inventory_schema": HelpEntry("库存数据覆盖", (
        ("记录内容", "日库存快照记录统计日期、仓库、商品和可售库存件数。"),
        ("可查询问题", "当天缺货、商品缺货天数排行、单商品日库存趋势。零库存和缺快照在结果中分开显示。"),
    ), "今天华东仓哪些商品缺货？"),
    "fulfillment_schema": HelpEntry("履约数据覆盖", (
        ("记录内容", "按订单记录发货时间和签收时间，并关联订单的支付与渠道数据。"),
        ("可查询问题", "渠道发货时长、48 小时按时发货率、超时待发货、签收率。全单缺记录时标识为状态未知。"),
    ), "最近30天各渠道的48小时按时发货率是多少？"),
    "marketing_schema": HelpEntry("流量与营销数据覆盖", (
        ("记录内容", "访问会话、浏览、加购、关联订单支付，以及按日期和渠道记录的模拟广告支出。"),
        ("覆盖边界", "现有数据可核对会话转化、CAC 和 ROAS。广告曝光、点击及素材级分析需要相应事件明细。"),
    ), "上月各渠道的获客成本和广告投入产出比是多少？"),
    "customer_schema": HelpEntry("用户经营数据覆盖", (
        ("记录内容", "用户所属地区、订单、渠道和有效支付历史。"),
        ("可查询问题", "购买人数、新老客、复购、90 天购买流失和购买留存。首购依赖可见交易历史。"),
    ), "本月购买用户数是多少？"),
    "sales_schema": HelpEntry("销售与售后数据覆盖", (
        ("记录内容", "订单的时间、状态、渠道，明细的商品、数量、单价和折扣，以及支付和退款记录。"),
        ("可查询问题", "GMV、销量、订单量、客单价、取消率、支付金额、退款金额和退款率。分组范围按指标口径确定。"),
    ), "最近30天GMV是多少？"),
}
HELP_ENTRIES = {**_METRIC_HELP, **_TOPICS}

_ALIASES = {name.casefold(): key for name, key in ALIASES.items()}
_ALIASES.update({
    "成交总额": "gmv", "aov": "aov", "退款率": "refund_rate", "购买人数": "buyers",
    "购买用户数": "buyers", "付费用户数": "buyers", "新客": "segments", "老客": "segments",
    "新老客": "segments", "新客与老客": "segments", "复购人数": "repeat_count", "复购率": "repeat_rate",
    "购买流失": "churn", "购买流失用户数": "churn", "购买留存": "retention", "留存率": "retention",
    "购买留存率": "retention", "转化率": "funnel", "漏斗转化率": "funnel", "流失率": "drop",
    "漏斗流失率": "drop", "cac": "cac", "获客成本": "cac", "roas": "roas", "广告投入产出比": "roas",
    "广告花费": "spend", "可售库存": "stock", "缺货天数": "stockout", "平均发货时长": "shipping",
    "48小时按时发货率": "sla", "按时发货率": "sla", "超48小时待发货订单数": "backlog", "签收率": "delivery",
})
_METRIC_NAME = "|".join(re.escape(name) for name in sorted(_ALIASES, key=len, reverse=True))
_DETAIL = re.compile(
    rf"(?:(?:解释|介绍|说明)(?:一下)?(?P<first>{_METRIC_NAME})(?:的)?(?:定义|口径|公式)?"
    rf"|(?P<second>{_METRIC_NAME})(?:(?:是)?(?:怎么|如何)(?:算(?:出来)?|计算|统计)(?:的)?"
    rf"|是什么意思|是什么(?:口径)?|(?:的)?(?:定义|口径|公式|分子|分母)(?:是什么|怎么算)?|以什么为分母))"
)
_TOPIC_ALIASES = {
    "仓库库存": "inventory_schema", "库存": "inventory_schema", "履约": "fulfillment_schema",
    "发货": "fulfillment_schema", "广告": "marketing_schema", "流量": "marketing_schema",
    "用户经营": "customer_schema", "用户": "customer_schema", "销售": "sales_schema",
    "订单": "sales_schema", "售后": "sales_schema", "退款": "sales_schema",
}
_TOPIC_NAME = "|".join(sorted(_TOPIC_ALIASES, key=len, reverse=True))
_SCHEMA = re.compile(
    rf"(?:目前|当前)?(?:(?:有哪些|支持哪些|能查哪些)(?P<first>{_TOPIC_NAME})数据"
    rf"|(?P<second>{_TOPIC_NAME})(?:数据)?(?:有哪些字段|都有哪些数据|有哪些数据|覆盖哪些字段|包含什么))"
)
_GMV_COMPARE = re.compile(r"(?:gmv|成交总额)(?:和|与)(?:支付金额|成功支付金额)(?:有)?什么区别")


def resolve_help_topic(question: str) -> str:
    """Match an entire help request. Mixed and data-query requests keep their original route."""
    text = compact_question(question).casefold()
    text = re.sub(r"^(?:请问|帮我|给我)[，,：:]?", "", text)
    text = re.sub(r"^(?:在datapeak里|datapeak的|你们的)[，,：:]?", "", text)
    if match := _DETAIL.fullmatch(text):
        return _ALIASES[match["first"] or match["second"]]
    if match := _SCHEMA.fullmatch(text):
        return _TOPIC_ALIASES[match["first"] or match["second"]]
    if _GMV_COMPARE.fullmatch(text):
        return "gmv_vs_payment"
    if text in {"数据覆盖哪些业务", "当前数据覆盖哪些业务", "演示数据覆盖多久", "数据覆盖多久"}:
        return "coverage"
    return ""
