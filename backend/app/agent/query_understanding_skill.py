"""验证模型改写与会话条件，生成可用于查询的标准问句。"""
import re
import time

from app.agent.followup import Followup, apply_followup
from app.agent.metric_catalog import ALIASES, METRICS, REGIONS, catalog_sql, period_bounds, resolve_catalog_task
from app.agent.state import AgentState
from app.agent.trace import trace_node

TIME_OPTIONS = ["最近7天", "最近30天", "上个月"]
REFUND_OPTIONS = ["金额退款率", "订单退款率"]


def _catalog_supports(task: dict) -> bool:
    if task.get("analysis_kind") == "contribution" and (
        task.get("metric_id") != "gmv" or task.get("dimensions") not in (["渠道"], ["销售渠道"])
    ):
        return False
    return bool(catalog_sql(task))


def _resolve_catalog_changes(previous: dict, changes: dict) -> dict | None:
    if not previous.get("metric_id") or not changes:
        return None
    updated = {**previous, **{
        key: changes[key] for key in ("time_range", "comparison_time_range", "dimensions", "limit")
        if key in changes
    }}
    if "metric" in changes:
        metric_id = ALIASES.get(changes["metric"])
        if not metric_id:
            return None
        updated = apply_followup(updated, Followup("metric_id", metric_id))
    if "region" in changes:
        region = changes["region"]
        if region and region not in REGIONS:
            return None
        updated = apply_followup(updated, Followup("filters" if region else "clear_region", region))
    if (
        ("limit" in changes and updated.get("analysis_kind") != "ranking")
        or (updated.get("analysis_kind") in ("comparison", "contribution") and not updated.get("comparison_time_range"))
    ):
        return None
    return updated if _catalog_supports(updated) else None


def _standard_catalog_question(task: dict) -> str:
    scope = [f"统计期为{task['time_range']}"]
    if task.get("comparison_time_range"):
        scope.append(f"对比期为{task['comparison_time_range']}")
    if task.get("filters"):
        scope.append("筛选" + "、".join(task["filters"]))
    if task.get("dimensions"):
        scope.append("按" + "、".join(task["dimensions"]) + "分组")
    metric = METRICS[task["metric_id"]].label
    action = f"统计{metric}"
    if task.get("analysis_kind") == "ranking":
        action += f"并按{metric}降序取前{task['limit']}名"
    if task.get("analysis_kind") == "contribution":
        action += "并计算各渠道对变化的贡献"
    return "，".join(scope + [action]) + "。"


def _recover_explicit_region(task: dict, proposal: str, question: str) -> None:
    """Recover a region represented in both the input and the parsed standard question."""
    rewritten = resolve_catalog_task(re.sub(r"^(?:请)?(?:查询|查看|统计)", "", proposal))
    filters = rewritten.get("filters")
    if (
        not task.get("filters") and filters
        and period_bounds(task["time_range"]) == period_bounds(rewritten["time_range"])
        and all(task.get(key) == rewritten.get(key) for key in ("metric_id", "analysis_kind", "dimensions", "limit"))
        and [region for region in REGIONS if region in question] == [filters[0].split("=", 1)[1]]
    ):
        task["filters"] = filters


def understand_query(state: AgentState) -> AgentState:
    start = time.perf_counter()
    model_query = state["model_query"]
    task = state["intent"]
    if model_query and state["query_complete"]:
        changes = model_query.get("changes")
        if changes is not None:
            updated = _resolve_catalog_changes(state["previous_task"], changes)
            if updated is None:
                state["intent"] = {}
                state["query_complete"] = False
                state["clarification_question"] = "这些调整暂时无法用于上一轮查询，请明确指标、统计期或筛选条件。"
            else:
                task = state["intent"] = updated
                state["resolved_followup"] = True
        elif kind := model_query.get("analysis_kind"):
            metrics = task.get("metrics", [])
            metric_id = ALIASES.get(metrics[0]) if len(metrics) == 1 else None
            parsed = {**task, "metric_id": metric_id, "analysis_kind": kind}
            if kind == "ranking":
                parsed["limit"] = model_query.get("limit")
                if parsed["limit"] is None:
                    state["query_complete"] = False
                    state["clarification_question"] = "你想看前几名？"
            if kind in ("comparison", "contribution") and not parsed.get("comparison_time_range"):
                state["query_complete"] = False
                state["clarification_question"] = "你想和哪个统计期对比？"
            if metric_id and not task.get("time_range"):
                state["query_complete"] = False
                state["clarification_question"] = "请补充要查询的统计时间。"
            if state["query_complete"] and metric_id and model_query["standard_question"]:
                _recover_explicit_region(parsed, model_query["standard_question"], state["user_question"])
            if state["query_complete"] and metric_id and _catalog_supports(parsed):
                parsed["metrics"] = [METRICS[metric_id].label]
                task = state["intent"] = parsed

    if state["query_complete"]:
        if task.get("metric_id") and (model_query or state["resolved_followup"]) and _catalog_supports(task):
            state["standard_question"] = _standard_catalog_question(task)
        elif model_query:
            state["standard_question"] = model_query["standard_question"]
    elif task.get("metrics") and not task.get("time_range") and "时间" in state["clarification_question"]:
        state["clarification_options"] = TIME_OPTIONS.copy()

    state["clarification_needed"] = not state["query_complete"]
    trace_node(
        state["trace"], state["request_id"], "query_understanding_skill", start,
        status="clarification" if state["clarification_needed"] else "ok",
        summary="检查标准问句、查询条件与会话继承",
    )
    return state
