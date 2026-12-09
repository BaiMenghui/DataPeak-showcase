"""NL2SQL 服务（阶段 3 核心）。

将用户自然语言问题转换为 SQL 草案：
1. 注入 Schema（表/字段/关系）+ 指标字典，约束模型只使用已知表字段和口径。
2. 调用大模型生成 SQL（结构化 JSON 输出）。
3. 返回 SQL 草案，交给 SQLGuard 校验后再执行。

安全：模型输出一律视为不可信输入，这里只负责"生成"，不负责"执行"。
"""
from __future__ import annotations

import logging
import json
from dataclasses import dataclass
from typing import Any

from app.core.config import PROJECT_ROOT
from app.database.schema import get_schema_context
from app.llm.client import LLMError, get_llm_client

logger = logging.getLogger(__name__)

# 指标字典路径（P0-1：复用 config 的健壮根目录定位，容器内外均能正确解析）
METRIC_DEFINITIONS_PATH = PROJECT_ROOT / "docs" / "metric-definitions.md"

# SQL 生成系统提示词（注入 Schema + 指标口径 + 约束）
SYSTEM_PROMPT_TEMPLATE = """你是企业数据分析助手，负责把用户的自然语言问题转换为 PostgreSQL 查询。

{metric_context}

{schema_context}

## 严格规则（必须遵守）
1. 只能生成一条 SELECT 只读查询语句，禁止 DDL/DML、多语句、子查询写操作。
2. 只能使用上面列出的表和字段，禁止臆造表名或字段名。
3. 指标口径以上面"指标字典"为准，禁止自行猜测。
4. 销售额 = 有效订单明细 quantity * unit_price 求和；有效订单状态为 completed 和 pending，排除 cancelled/refunded。
5. 订单数必须对订单去重（COUNT DISTINCT），不能数明细行。
6. 时间字段以指标字典为准。订单指标使用 orders.order_time，支付金额使用 payments.paid_at，退款金额使用 refunds.refund_time。
7. 禁止用 COALESCE/IFNULL 把 SUM、AVG 等聚合在"无匹配数据"时产生的 NULL 改成 0；查询无匹配数据（如商品/地区不存在、时间段无记录）时，让聚合自然返回 NULL，系统会识别为"没有符合条件的数据"，而不是"销量为 0"。
8. 只输出一个 JSON 对象，格式固定为：
   {{"sql": "<生成的 SQL>", "explanation": "<一句话说明查询逻辑>"}}
   不要输出任何 JSON 之外的内容，不要使用 Markdown 代码块。
"""


@dataclass
class NL2SQLResult:
    """NL2SQL 生成结果。"""
    sql: str
    explanation: str
    raw: dict[str, Any] | None = None
    usage: dict[str, int] | None = None


def _load_metric_context() -> str:
    """读取指标字典（docs/metric-definitions.md）作为提示词上下文。"""
    try:
        if METRIC_DEFINITIONS_PATH.exists():
            return METRIC_DEFINITIONS_PATH.read_text(encoding="utf-8")
    except OSError:
        logger.warning("无法读取指标字典 %s，使用空指标上下文", METRIC_DEFINITIONS_PATH)
    return ""


class NL2SQLService:
    """自然语言 → SQL 草案生成服务。"""

    def __init__(self) -> None:
        self._client = get_llm_client()

    def generate(
        self, question: str, history_context: str = "", db_error: str = "",
        *, task: dict[str, Any] | None = None,
    ) -> NL2SQLResult:
        """根据用户问题生成 SQL 草案。

        Args:
            question: 用户自然语言问题。
            history_context: 历史对话上下文（用于理解指代，如"排名第一的商品"）。
            db_error: 上次执行失败的脱敏错误（用于修复 SQL，重试场景）。
            task: 已确认的指标、维度、时间和筛选条件。

        Returns:
            NL2SQLResult（含 SQL 草案与说明）。

        Raises:
            LLMError: 模型调用失败。
            ValueError: 模型输出不是合法 JSON 或缺少 sql 字段。
        """
        if not question or not question.strip():
            raise ValueError("问题不能为空")

        system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            metric_context=_load_metric_context(),
            schema_context=get_schema_context(),
        )
        system_prompt += (
            "\n9. 若用户消息附有结构化任务，优先使用其明确给出的指标、维度、时间和筛选条件。"
            "goal 只补充排名或聚合要求，若与任务字段冲突以字段为准。历史仅用于解析未展开的指代。"
            "使用业务表真实字段和表别名，避免 CTE、UNION、未列出的表和函数。"
        )
        if task and task.get("comparison_time_range"):
            system_prompt += (
                "\n## 两期对比（本轮必须返回两期）\n"
                "同时计算 time_range 本期与 comparison_time_range 对比期。两期使用同一指标定义、分组和筛选。"
                "每个指标必须返回两个 SQL 列别名，比如 orders_current 和 orders_comparison。"
                "使用单条 SELECT 的独立条件聚合，例如 "
                "COUNT(DISTINCT CASE WHEN <本期时间条件> THEN o.id END) AS orders_current, "
                "COUNT(DISTINCT CASE WHEN <对比期时间条件> THEN o.id END) AS orders_comparison。"
                "不要用仅限其中一段时间的 WHERE 排除另一段时间的数据。"
            )
        # 重试场景：把脱敏错误回传给模型，要求修复（P1-6）
        if db_error:
            system_prompt += (
                f"\n\n## 上次执行失败的错误信息（已脱敏）\n{db_error}\n"
                "请根据该错误修正 SQL（如修正字段名、表名或语法），重新生成一条可执行的只读查询。"
            )

        user_content = question.strip()
        if task:
            user_content += "\n\n结构化任务：\n" + json.dumps(task, ensure_ascii=False)
        if history_context:
            user_content += "\n\n指代用的历史数据：\n" + history_context
        result = self._client.chat(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            json_mode=True,
        )

        data = result.get("json")
        if not isinstance(data, dict):
            raise ValueError("模型未返回合法 JSON 对象")

        sql = (data.get("sql") or "").strip()
        if not sql:
            raise ValueError("模型返回的 JSON 缺少 sql 字段")

        explanation = str(data.get("explanation") or "").strip()
        return NL2SQLResult(
            sql=sql, explanation=explanation, raw=data, usage=result.get("usage")
        )


# 单例
_service: NL2SQLService | None = None


def get_nl2sql_service() -> NL2SQLService:
    global _service
    if _service is None:
        _service = NL2SQLService()
    return _service
