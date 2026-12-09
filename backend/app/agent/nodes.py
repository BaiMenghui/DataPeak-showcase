"""LangGraph Agent 节点实现（阶段 4）。

节点：意图识别、查询规划、Schema/指标读取、SQL 生成、安全校验、
数据库执行、Pandas 分析、响应生成。

依据手册第 4.1 节节点流程图。每个节点只做一件事，通过 State 传递数据。
模型只负责理解和生成，安全由独立节点决定。
"""
from __future__ import annotations

import json
import re
import time
from typing import Any

import sqlglot
from sqlalchemy.exc import OperationalError

from app.agent.chart_spec import available_chart_types
from app.agent.customer_metrics import (
    AMBIGUOUS_CHURN, PURCHASE_INPUT_LIMIT, PURCHASE_SQL,
    customer_task_supported, resolve_customer_task,
)
from app.agent.followup import (
    AMBIGUOUS_REFERENCE,
    BARE_METRIC,
    CHART_TYPES,
    NEW_TOPIC,
    WRITE_REQUEST,
    apply_followup,
    parse_followup,
    parse_ranking_refinements,
)
from app.agent.metric_catalog import (
    ALIASES, AMBIGUOUS_REFUND, DAILY_REPORT, FUNNEL, METRICS, PERIOD_REPORT, catalog_sql, compact_question,
    daily_report_sql, normalize_report_period, period_report_sql, resolve_catalog_task, resolve_daily_report,
    resolve_period_report,
)
from app.agent.metric_help_catalog import resolve_help_topic
from app.agent.query_understanding_skill import REFUND_OPTIONS, TIME_OPTIONS
from app.agent.router import (
    INTENT_SYSTEM_PROMPT,
    ROUTER_CLARIFICATION,
    ROUTER_UNAVAILABLE,
    RouterDecision,
)
from app.agent.state import AgentState
from app.agent.trace import accumulate_usage, trace_node
from app.agent.operations_metrics import (
    CLARIFICATION as OPERATIONS_CLARIFICATION,
    INPUT_LIMIT as OPERATIONS_INPUT_LIMIT,
    operations_sql, operations_task_supported, resolve_operations_task,
)
from app.agent.traffic_metrics import OUT_OF_SCOPE, TRAFFIC_INPUT_LIMIT, resolve_traffic_task, traffic_sql, traffic_task_supported
from app.core.config import get_settings
from app.database.executor import get_readonly_executor
from app.database.schema import get_schema_context
from app.database.sql_guard import get_sql_guard
from app.llm.client import LLMError, get_llm_client
from app.services.nl2sql import get_nl2sql_service


def _clarify_refund_metric(state: AgentState, period: str) -> None:
    state["intent_type"] = "data_query"
    state["intent"] = {"pending_refund_period": period}
    state["clarification_question"] = "你想看金额退款率（退款金额 ÷ 支付金额），还是订单退款率（发生退款的有效订单占比）？"
    state["clarification_options"] = REFUND_OPTIONS.copy()


def _resolve_local_intent(state: AgentState) -> str:
    question = NEW_TOPIC.sub("", state["user_question"], count=1)
    if WRITE_REQUEST.search(question):
        state["intent_type"] = "safety"
        return "local_write_request"

    report_task = resolve_daily_report(question) or resolve_period_report(question)
    if report_task:
        state["intent_type"] = "data_query"
        state["intent"] = report_task
        state["query_complete"] = True
        state["history_context"] = ""
        return "local_commerce_report"

    previous = state["previous_task"]
    metric_choice = compact_question(question)
    if "pending_refund_period" in previous and metric_choice in REFUND_OPTIONS:
        period = previous["pending_refund_period"]
        state["intent_type"] = "data_query"
        state["intent"] = {
            "metric_id": ALIASES[metric_choice], "metrics": [metric_choice],
            "analysis_kind": "total", "time_range": period,
        }
        state["query_complete"] = bool(period)
        state["resolved_followup"] = True
        if not period:
            state["clarification_question"] = "请补充退款率的统计时间。"
            state["clarification_options"] = TIME_OPTIONS.copy()
        return "local_refund_metric_choice"

    help_topic = resolve_help_topic(question)
    if help_topic:
        state["intent_type"] = "meta"
        state["help_topic"] = help_topic
        return "local_metric_help"

    operations_task = resolve_operations_task(question)
    if operations_task:
        state["clarification_question"] = operations_task.get("operation_clarification", "")
        if not state["clarification_question"]:
            state["intent_type"] = "data_query"
            state["intent"] = operations_task
            state["query_complete"] = True
            state["history_context"] = ""
        return "local_operations_catalog"

    customer_task = resolve_customer_task(question)
    if customer_task:
        state["intent_type"] = "data_query"
        state["intent"] = customer_task
        state["clarification_question"] = customer_task.get("customer_clarification", "")
        state["query_complete"] = not state["clarification_question"]
        state["history_context"] = ""
        return "local_customer_catalog"

    if AMBIGUOUS_CHURN.fullmatch(compact_question(question)):
        state["clarification_question"] = (
            "你想查截至某日已连续 90 天未购买的人数，还是统计期内新达到 90 天的人数？"
            "例如可以问「截至上月底购买流失用户数是多少？」"
        )
        return "local_customer_clarification"

    if OUT_OF_SCOPE.search(question) and re.search(r"广告|曝光|素材|转化|归因", question):
        state["intent_type"] = "unsupported"
        state["answer"] = "当前数据支持访问、浏览、加购、支付，以及按渠道汇总的广告花费。曝光、广告点击和投放计划需要相应数据。"
        return "local_missing_funnel_data"

    traffic_task = resolve_traffic_task(question)
    if traffic_task:
        state["intent_type"] = "data_query"
        state["intent"] = traffic_task
        state["query_complete"] = not traffic_task["traffic_clarification"] and traffic_task_supported(traffic_task)
        if not state["query_complete"]:
            state["clarification_question"] = traffic_task["traffic_clarification"] or "请指定统计期，例如上月或最近30天。"
        state["history_context"] = ""
        return "local_traffic_catalog"

    if FUNNEL.search(question):
        state["clarification_question"] = "请明确转化的起点和终点，例如「上月从访问到支付的转化率是多少？」"
        return "local_traffic_clarification"

    refund = AMBIGUOUS_REFUND.fullmatch(compact_question(question))
    if refund:
        _clarify_refund_metric(state, refund["period"] or "")
        return "local_metric_clarification"

    catalog_task = resolve_catalog_task(question)
    if catalog_task:
        state["intent_type"] = "data_query"
        state["intent"] = catalog_task
        state["query_complete"] = True
        state["history_context"] = ""
        return "local_metric_catalog"

    task = state["previous_task"]
    refinements = parse_ranking_refinements(question)
    if refinements and (task.get("analysis_kind") == "ranking" or any(
        change.field == "metric_id" for change in refinements
    )):
        if task.get("analysis_kind") != "ranking":
            state["clarification_question"] = "请先指定要排序的对象和统计期，例如「上月销量前五的商品」。"
            return "local_ranking_refinement"
        fields = {"filters" if change.field == "clear_region" else change.field for change in refinements}
        if len(fields) != len(refinements):
            state["clarification_question"] = "这次对同一个条件有多处修改，请指定最终要使用的值。"
            return "local_ranking_refinement"
        updated = task
        for change in refinements:
            updated = apply_followup(updated, change)
        if not catalog_sql(updated):
            state["clarification_question"] = "这些条件暂时无法一起用于当前排行。请确认指标、统计期和名次范围（1 到 50）。"
            return "local_ranking_refinement"
        state["intent_type"] = "data_query"
        state["intent"] = updated
        state["resolved_followup"] = True
        state["query_complete"] = True
        return "local_ranking_refinement"

    followup = parse_followup(question)
    if followup:
        if followup.field == "chart_type":
            chart = state["previous_chart"]
            supported = available_chart_types(chart)
            if chart.get("chart_type") in CHART_TYPES.values() and CHART_TYPES[followup.value] in supported:
                state["intent_type"] = "data_query"
                state["chart_reused"] = True
                state["chart_type"] = CHART_TYPES[followup.value]
            elif chart.get("chart_type") in CHART_TYPES.values():
                names = [name for name, key in CHART_TYPES.items() if key in supported]
                state["clarification_question"] = f"这份结果适合用{'、'.join(names)}展示。请选一种可用图表。"
            else:
                state["clarification_question"] = "当前没有可复用的图表，请先提出一个可分组的数据查询。"
        elif not task.get("metrics"):
            state["clarification_question"] = "请告诉我想查看哪个指标，例如订单量或 GMV。"
        else:
            if task.get("analysis_kind") in (DAILY_REPORT, PERIOD_REPORT):
                report_question = f"{followup.value}经营汇报"
                report = (resolve_daily_report(report_question) or resolve_period_report(report_question)
                          if followup.field == "time_range" else {})
                if report:
                    state["intent_type"] = "data_query"
                    state["intent"] = report
                    state["query_complete"] = True
                    state["resolved_followup"] = True
                else:
                    state["clarification_question"] = "可以切换经营汇报的统计期，例如「那最近三天呢？」或「那本月呢？」。"
                return "local_commerce_report_followup"
            updated = apply_followup(task, followup)
            if followup.field == "limit":
                if task.get("analysis_kind") != "ranking":
                    state["clarification_question"] = "请先查询一个排行，例如「最近30天销量最高的10个商品」。"
                    return "local_followup"
                if not 1 <= updated["limit"] <= 50:
                    state["clarification_question"] = "排行榜支持 1 到 50 名，请告诉我想看前几名。"
                    return "local_followup"
            if task.get("customer_metric") and not customer_task_supported(updated):
                state["clarification_question"] = "这项用户经营查询暂可按原分组和支持的时间范围统计，请明确时间或重新指定问题。"
                return "local_followup"
            if task.get("operation_metric") and not operations_task_supported(updated):
                state["clarification_question"] = OPERATIONS_CLARIFICATION
                return "local_followup"
            if task.get("traffic_metric") and not traffic_task_supported(updated):
                state["clarification_question"] = "这项查询支持单个统计期和渠道拆分，请明确所需的时间或渠道分组。"
                return "local_followup"
            state["intent_type"] = "data_query"
            state["intent"] = updated
            state["resolved_followup"] = True
            state["query_complete"] = state["previous_task_complete"] or (
                followup.field == "time_range" and bool(updated.get("time_range"))
            )
            if followup.field == "comparison_time_range" and (
                not updated.get("time_range") or updated["time_range"] == updated["comparison_time_range"]
            ):
                state["intent"] = task
                state["query_complete"] = False
                state["clarification_question"] = "请指定一个不同于对比期的统计时间。"
            state["chart_type"] = updated.get("chart_type", "")
        return "local_followup"

    if not task and AMBIGUOUS_REFERENCE.match(question):
        state["clarification_question"] = "当前会话还没有数据任务，请告诉我想查看的指标和时间范围。"
        return "local_missing_context"

    metric = BARE_METRIC.fullmatch(compact_question(question))
    if metric:
        metric_id = ALIASES[metric["metric"].upper()]
        # A daily summary or a pending date-only question can be narrowed to one metric.
        scope = task.get("analysis_kind") == DAILY_REPORT or (
            not state["previous_task_complete"] and not task.get("metrics")
            and not task.get("filters") and not task.get("dimensions")
        )
        period = normalize_report_period(task.get("time_range", "")) if scope else ""
        state["intent_type"] = "data_query"
        state["intent"] = {
            "metric_id": metric_id, "metrics": [METRICS[metric_id].label],
            "analysis_kind": "total", "time_range": period,
        }
        if catalog_sql(state["intent"]):
            state["query_complete"] = True
            state["resolved_followup"] = True
            return "local_metric_inherited_period"
        state["intent"]["time_range"] = ""
        state["clarification_question"] = "请补充统计时间，例如最近7天或上个月。"
        return "local_missing_time"
    return ""


def identify_intent(state: AgentState) -> AgentState:
    """验证路由结果，只接受明确、符合协议的意图。"""
    start = time.perf_counter()
    reason = _resolve_local_intent(state)
    config = get_settings()
    if config.public_demo and not config.public_model_enabled and not reason:
        state["intent_type"] = "unsupported"
        reason = "public_demo_catalog_only"
    if reason:
        trace_node(
            state["trace"], state["request_id"], "intent", start,
            status="ok" if state["intent_type"] and not state["clarification_question"] else "clarification",
            summary=f"intent_type={state['intent_type'] or 'undetermined'} reason={reason}",
            token_usage=state["token_usage"],
        )
        return state

    messages = [{"role": "system", "content": INTENT_SYSTEM_PROMPT}]
    previous = state["previous_task"]
    if previous:
        last_task = {key: previous[key] for key in (
            "metrics", "dimensions", "time_range", "comparison_time_range", "filters",
            "analysis_kind", "limit", "pending_refund_period",
        ) if key in previous}
        messages.append({"role": "user", "content": "上一轮结构化任务，仅供理解："
                         + json.dumps(last_task, ensure_ascii=False)})
    history = state.get("history_context", "")
    if history:
        messages.append({"role": "user", "content": f"参考用的历史对话：\n{history}"})
    messages.append({"role": "user", "content": state["user_question"]})
    status = "ok"
    error_type = ""
    try:
        result = get_llm_client().chat(messages, json_mode=True)
        accumulate_usage(state, result.get("usage"))
        decision = RouterDecision.model_validate(result.get("json"))
        if decision.confidence == "low":
            state["clarification_question"] = ROUTER_CLARIFICATION
            status = "clarification"
            reason = "low_confidence"
        else:
            state["intent_type"] = decision.intent_type
            if decision.intent_type == "data_query":
                state["intent"] = decision.model_dump(
                    include={"goal", "metrics", "dimensions", "time_range", "comparison_time_range", "filters", "chart_type"}
                )
                changes = decision.changes.model_dump(exclude_none=True) if decision.changes is not None else {}
                state["model_query"] = {
                    "standard_question": decision.standard_question,
                    "analysis_kind": decision.analysis_kind,
                    "limit": decision.limit,
                    "changes": changes or None,
                }
                state["query_complete"] = decision.complete
                state["chart_type"] = decision.chart_type
                if not decision.uses_history and not changes:
                    state["history_context"] = ""
                if decision.missing:
                    state["clarification_question"] = f"还需要补充：{decision.missing}"
                if decision.metrics == ["退款率"]:
                    _clarify_refund_metric(state, decision.time_range)
                    state["query_complete"] = False
            reason = "validated"
    except (LLMError, ValueError) as exc:
        state["clarification_question"] = ROUTER_UNAVAILABLE
        status = "error"
        error_type = type(exc).__name__
        reason = exc.kind if isinstance(exc, LLMError) else "invalid_output"
        state["errors"].append({"node": "intent", "error_type": error_type, "message": reason})

    trace_node(
        state["trace"], state["request_id"], "intent", start,
        status=status, error_type=error_type,
        summary=f"intent_type={state.get('intent_type') or 'undetermined'} reason={reason}",
        token_usage=state["token_usage"],
    )
    return state


def plan_query(state: AgentState) -> AgentState:
    """查询规划节点：基于意图组织查询步骤（MVP 为单步 SQL）。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")

    intent = state.get("intent", {})
    state["query_plan"] = {
        "steps": [
            {
                "description": "生成单条只读 SQL 查询",
                "intent": intent,
            }
        ]
    }
    trace_node(
        state["trace"], request_id, "planner",
        start, summary="单步查询计划",
    )
    return state


def load_context(state: AgentState) -> AgentState:
    """Schema/指标字典读取节点：注入可用表字段与指标口径。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")

    state["schema_context"] = {"schema_text": get_schema_context()}
    state["metric_context"] = {"loaded": True}

    trace_node(
        state["trace"], request_id, "context",
        start, summary="读取 Schema 与指标字典",
    )
    return state


def _classify_db_error(exc: Exception) -> tuple[str, bool]:
    """Use SQLSTATE and fixed messages to keep connection and query details private."""
    code = getattr(getattr(exc, "orig", exc), "sqlstate", None) or ""
    if code in ("42501", "25006"):
        return "权限不足：只读账号无法执行该操作", False
    if code == "57014":
        return "查询超时，请缩小查询范围", False
    if code.startswith(("08", "28")) or (isinstance(exc, OperationalError) and not code):
        return "数据库连接失败", False
    if code in ("42601", "42703", "42P01", "42702", "42883", "42803"):
        return "查询字段、分组或 SQL 语法不符合业务 Schema", True
    return "数据库查询失败", False


def generate_sql(state: AgentState) -> AgentState:
    """SQL 生成节点：调用 NL2SQL 服务生成 SQL 草案。

    若为执行失败后的重试，把脱敏的数据库错误回传给模型以修复 SQL（P1-6）。
    """
    start = time.perf_counter()
    request_id = state.get("request_id", "")
    question = state.get("standard_question") or state.get("user_question", "")
    db_error = state.get("last_db_error", "")
    report_kind = state["intent"].get("analysis_kind")
    if report_kind in (DAILY_REPORT, PERIOD_REPORT):
        builder = daily_report_sql if report_kind == DAILY_REPORT else period_report_sql
        state["query_plan"]["source"] = report_kind
        state["sql_draft"] = builder(state["intent"]) or ""
        state["sql_valid"] = False
        state["rejection_reason"] = ""
        trace_node(state["trace"], request_id, "sql_gen", start, summary="使用固定经营汇报查询")
        return state

    if state["intent"].get("operation_metric"):
        statements = operations_sql(state["intent"])
        state["query_plan"].update({"source": "operations_catalog", "statements": statements})
        state["sql_draft"] = next(iter(statements.values()))
        state["sql_valid"] = False
        state["rejection_reason"] = ""
        trace_node(state["trace"], request_id, "sql_gen", start, summary="使用固定库存与履约查询")
        return state

    if state["intent"].get("traffic_metric"):
        statements = traffic_sql(state["intent"])
        state["query_plan"].update({"source": "traffic_catalog", "statements": statements})
        state["sql_draft"] = statements["events"]
        state["sql_valid"] = False
        state["rejection_reason"] = ""
        trace_node(state["trace"], request_id, "sql_gen", start, summary="使用固定流量和归因查询")
        return state

    if state["intent"].get("customer_metric"):
        state["query_plan"]["source"] = "customer_catalog"
        state["sql_draft"] = PURCHASE_SQL
        state["sql_valid"] = False
        state["rejection_reason"] = ""
        trace_node(state["trace"], request_id, "sql_gen", start, summary="使用固定的成功支付记录查询")
        return state

    catalog_statement = catalog_sql(state["intent"])
    state["query_plan"]["source"] = "catalog" if catalog_statement and not db_error else "model"
    if catalog_statement and not db_error:
        state["sql_draft"] = catalog_statement
        state["sql_valid"] = False
        state["rejection_reason"] = ""
        trace_node(state["trace"], request_id, "sql_gen", start, summary="使用指标目录生成 SQL")
        return state

    config = get_settings()
    if config.public_demo and not config.public_model_enabled:
        state["sql_draft"] = ""
        state["sql_valid"] = False
        trace_node(state["trace"], request_id, "sql_gen", start, status="error", summary="公网演示仅使用固定查询")
        return state

    try:
        result = get_nl2sql_service().generate(
            question,
            history_context="" if state["resolved_followup"] else state.get("history_context", ""),
            db_error=db_error,
            task=state["intent"],
        )
        accumulate_usage(state, result.usage)
        state["sql_draft"] = result.sql
        state["sql_valid"] = False  # 待安全校验
        state["rejection_reason"] = ""
        trace_node(
            state["trace"], request_id, "sql_gen",
            start, summary=f"生成 SQL 草案（{len(result.sql)} 字符）",
        )
    except (LLMError, ValueError) as exc:
        state["sql_draft"] = ""
        state["errors"].append(
            {"node": "sql_gen", "error_type": type(exc).__name__, "message": str(exc)}
        )
        trace_node(
            state["trace"], request_id, "sql_gen",
            start, status="error", error_type=type(exc).__name__,
            summary="SQL 生成失败",
        )
    return state


def validate_sql(state: AgentState) -> AgentState:
    """SQL 安全校验节点：用 SQLGuard 校验 SQL 草案（硬门禁，不可绕过）。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")
    sql = state.get("sql_draft", "")

    guard = get_sql_guard()
    result = guard.validate(sql)
    if result.allowed:
        for statement in state["query_plan"].get("statements", {}).values():
            if statement == sql:
                continue
            result = guard.validate(statement)
            if not result.allowed:
                break
    state["comparison_shape_error"] = False
    if result.allowed and state["intent"].get("comparison_time_range"):
        columns = {name.lower() for name in sqlglot.parse_one(sql, read="postgres").named_selects}
        current = {name.removesuffix("_current") for name in columns if name.endswith("_current")}
        comparison = {name.removesuffix("_comparison") for name in columns if name.endswith("_comparison")}
        if current != comparison or len(current) < len(state["intent"]["metrics"]):
            state["comparison_shape_error"] = True
            state["last_db_error"] = "对比 SQL 必须为每个指标返回成对的 _current 和 _comparison 列。"
            state["sql_valid"] = False
            state["retryable_error"] = True
            trace_node(
                state["trace"], request_id, "sql_guard", start,
                status="error", error_type="comparison_shape", summary="对比结果缺少成对的指标列",
            )
            return state
    state["sql_valid"] = result.allowed
    state["rejection_reason"] = "" if result.allowed else result.reason

    trace_node(
        state["trace"], request_id, "sql_guard",
        start,
        status="ok" if result.allowed else "rejected",
        summary="" if result.allowed else f"拒绝：{result.reason}",
    )
    return state


def execute_sql(state: AgentState) -> AgentState:
    """数据库执行节点：用只读账号执行已通过校验的 SQL。"""
    start = time.perf_counter()
    request_id = state.get("request_id", "")
    sql = state.get("sql_draft", "")

    try:
        executor = get_readonly_executor()
        source = state["query_plan"].get("source")
        if source in ("operations_catalog", "traffic_catalog"):
            limit = OPERATIONS_INPUT_LIMIT if source == "operations_catalog" else TRAFFIC_INPUT_LIMIT
            inputs = executor.execute_aggregation_inputs(state["query_plan"]["statements"], limit=limit)
            if any(result.truncated for result in inputs.values()):
                state["answer"] = (
                    "库存或履约明细超过统计上限，请缩小查询范围。" if source == "operations_catalog"
                    else "流量或支付历史超过当前部署的完整计算上限，本次无法给出可靠的统计。"
                )
                raise ValueError("业务明细超过聚合上限")
            state["analysis_inputs"] = inputs
            row_count = sum(result.row_count for result in inputs.values())
        elif source == "customer_catalog":
            result = executor.execute(sql, aggregation_input_limit=PURCHASE_INPUT_LIMIT)
            if result.truncated:
                state["answer"] = "购买历史超过当前部署的完整计算上限，本次无法给出可靠的统计。"
                raise ValueError("购买历史超过聚合输入上限")
            state["analysis_inputs"] = {"purchases": result}
            row_count = result.row_count
        else:
            result = executor.execute(sql)
            state["query_result"] = result.rows
            state["query_columns"] = result.columns
            state["query_truncated"] = result.truncated
            row_count = result.row_count
        trace_node(state["trace"], request_id, "executor", start, summary=f"返回 {row_count} 行")
    except Exception as exc:
        state["query_result"] = []
        state["query_columns"] = []
        # 分类并脱敏数据库错误（P1-6），记录供 SQL 修复重试用
        sanitized, retryable = _classify_db_error(exc)
        state["last_db_error"] = sanitized
        state["retryable_error"] = retryable and state["query_plan"].get("source") not in (
            "customer_catalog", "traffic_catalog", "operations_catalog", DAILY_REPORT, PERIOD_REPORT,
        )
        if not state["retryable_error"] and not state["answer"]:
            state["answer"] = sanitized
        state["errors"].append(
            {"node": "executor", "error_type": type(exc).__name__, "message": sanitized}
        )
        trace_node(
            state["trace"], request_id, "executor",
            start, status="error", error_type=type(exc).__name__,
            summary="查询执行失败",
        )
    return state
