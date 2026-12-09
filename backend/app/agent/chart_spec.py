"""根据业务目的和实际结果绑定图表维度、指标与系列。"""
from datetime import datetime, timezone
from math import isfinite
from decimal import Decimal
import re

from app.agent.customer_metrics import BUYERS, REPEAT, RETENTION, SEGMENTS
from app.agent.followup import CHART_TYPES
from app.agent.metric_catalog import DAILY_METRICS, DAILY_REPORT, METRICS, PERIOD_REPORT

_CARTESIAN = {"bar", "horizontal_bar", "grouped_bar", "line", "pie"}
_CHART_TYPES = set(CHART_TYPES.values()) | {"metric"}
_DIMENSION = re.compile(r"dimension(?:_\d+)?|(?:.+_)?(?:id|code|date|day|week|month)|period|zip|postal_code")
_DATE_LABEL = re.compile(r"(\d{4})-(\d{1,2})(?:-(\d{1,2})([ T].+)?)?")
_METRIC_UNITS = {
    **{key: metric.unit for key, metric in METRICS.items()},
    "gross_gmv": "元", "net_gmv": "元", "sales_amount": "元", "payment_amount": "元",
    "buyer_count": "人", "customer_count": "人", "user_count": "人",
    "order_count": "笔", "quantity_sold": "件", "available_qty": "件",
}


def available_chart_types(spec: dict) -> list[str]:
    """Read the supported types, also accepting previously stored single-type specs."""
    kind = spec.get("chart_type")
    if kind not in _CHART_TYPES:
        return []
    return [item for item in (spec.get("available_types") or [kind]) if item in _CHART_TYPES]


def _date_key(label: str) -> datetime | None:
    match = _DATE_LABEL.fullmatch(label)
    if not match:
        return None
    year, month, day, tail = match.groups()
    try:
        value = datetime.fromisoformat(f"{year}-{int(month):02d}-{int(day or 1):02d}{tail or ''}")
    except ValueError:
        return None
    return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value


def _series_unit(key: str, catalog_unit: str) -> str:
    base = key.removesuffix("_current").removesuffix("_comparison")
    return catalog_unit if base in ("metric", "metric_value") else _METRIC_UNITS.get(base, "")


def _bind_views(entries: list[dict], catalog_unit: str) -> dict:
    """Keep incompatible units on separate views. Unpaired unlabelled units remain independent."""
    groups = {}
    for entry in entries:
        key = entry["key"].removesuffix("_current").removesuffix("_comparison")
        unit = _series_unit(entry["key"], catalog_unit)
        bucket = ("unit", unit) if unit else ("metric", key)
        if bucket not in groups:
            groups[bucket] = {"key": key, "label": entry["name"], "unit": unit, "series": []}
        groups[bucket]["series"].append(entry)
    views = list(groups.values())
    first = views[0]
    result = {"unit": first["unit"], "series": first["series"]}
    if len(views) > 1:
        for view in views:
            if len(view["series"]) > 1:
                view["label"] = "、".join(dict.fromkeys(entry["name"].rsplit(" · ", 1)[-1] for entry in view["series"]))
        result["views"] = views
    return result


def validate_chart_spec(spec: dict) -> bool:
    """Check the chart payload before ECharts receives it."""
    kind = spec.get("chart_type")
    if kind == "none":
        return bool(spec.get("reason"))
    if kind not in available_chart_types(spec):
        return False
    if kind == "metric":
        return _number(spec["metric"]["value"]) is not None
    if kind == "heatmap":
        return any(_number(cell["rate"]) is not None for cell in spec["cells"])
    if kind == "funnel":
        return any((_number(stage["count"]) or 0) > 0 for stage in spec["stages"])
    if kind == "waterfall":
        return bool(spec["steps"]) and all(
            _number(step[field]) is not None for step in spec["steps"] for field in ("from", "to", "value")
        )
    labels = spec["labels"]
    if kind not in _CARTESIAN or not labels or len(set(labels)) != len(labels):
        return False
    collections = [spec["series"], *(view["series"] for view in spec.get("views", []))]
    return all(
        series and all(len(entry["data"]) == len(labels) for entry in series)
        for series in collections
    ) and any(_number(value) is not None for series in collections for entry in series for value in entry["data"])



def _number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def _waterfall(contribution: dict) -> list[dict]:
    total = Decimal(contribution["comparison_total"])
    steps = [{"name": contribution["comparison_period"], "from": 0, "to": float(total), "value": float(total), "kind": "total"}]
    for item in contribution["items"]:
        change = Decimal(item["change"])
        after = total + change
        steps.append({"name": item["name"], "from": float(total), "to": float(after), "value": float(change), "kind": "increase" if change >= 0 else "decrease"})
        total = after
    steps.append({"name": contribution["current_period"], "from": 0, "to": float(total), "value": float(total), "kind": "total"})
    return steps


def build_chart_spec(state: dict, columns: list, rows: list) -> dict:
    task = state.get("intent", {})
    if task.get("analysis_kind") in (DAILY_REPORT, PERIOD_REPORT):
        values = dict(zip(columns, rows[0]))
        is_comparison = task["analysis_kind"] == PERIOD_REPORT
        suffixes = ("_current", "_comparison") if is_comparison else ("",)
        labels = [task["time_range"], task["comparison_time_range"]] if is_comparison else [str(values["report_date"])]
        if not is_comparison and "report_end" in values:
            labels = [task["time_range"]]
        entries = [
            {"key": key, "name": METRICS[key].label, "data": [_number(values[key + suffix]) for suffix in suffixes]}
            for key in DAILY_METRICS
        ]
        return {
            "title": "经营同期对比" if is_comparison else ("经营汇总" if "report_end" in values else "经营日报"),
            "chart_type": "grouped_bar", "type": "grouped_bar",
            "available_types": ["grouped_bar"], "labels": labels,
            **_bind_views(entries, ""),
        }
    if task.get("operation_metric"):
        return _operations_chart_spec(task, rows)
    if task.get("traffic_metric"):
        return _traffic_chart_spec(task, rows)
    if task.get("customer_metric"):
        return _customer_chart_spec(task, columns, rows)
    metric = METRICS.get(task.get("metric_id"))
    question = state.get("user_question", "")
    title = question
    if metric:
        title = f"{task['time_range']} {metric.label}"
        if task.get("comparison_time_range"):
            title = f"{title}与{task['comparison_time_range']}对比"
        if task.get("dimensions"):
            title += " · " + " / ".join(task["dimensions"])
    unit = metric.unit if metric else ""
    common = {"title": title, "unit": unit}
    contribution = state.get("analysis", {}).get("contribution")
    if contribution:
        common["title"] = "渠道 GMV 变化贡献"
        return {**common, "chart_type": "waterfall", "type": "waterfall",
                "available_types": ["waterfall"], "steps": _waterfall(contribution)}

    numeric = {name: [_number(row[index]) for row in rows] for index, name in enumerate(columns)}
    numeric_columns = [
        name for index, name in enumerate(columns)
        if not _DIMENSION.fullmatch(name)
        and any(value is not None for value in numeric[name])
        and all(value is not None or row[index] is None for value, row in zip(numeric[name], rows))
    ]
    if not numeric_columns:
        return {"chart_type": "none", "reason": "结果缺少可绘制的数值"}

    candidates = set(numeric_columns)
    candidates.update(
        name for index, name in enumerate(columns)
        if name.endswith(("_current", "_comparison")) and all(row[index] is None for row in rows)
    )
    pairs = [name for name in columns if name in candidates and name.endswith("_current")
             and f"{name.removesuffix('_current')}_comparison" in candidates]
    pair_columns = {column for current in pairs
                    for column in (current, f"{current.removesuffix('_current')}_comparison")}
    dim_indices = [index for index, name in enumerate(columns) if name not in numeric_columns and name not in pair_columns]
    labels = [" / ".join(str(row[index]) for index in dim_indices) if dim_indices else "合计" for row in rows]
    if len(set(labels)) != len(labels):
        return {"chart_type": "none", "reason": "分组标签重复，请缩小查询范围或明确分组"}

    if len(rows) == 1 and len(numeric_columns) == 1 and not pairs and not dim_indices:
        name = numeric_columns[0]
        return {**common, "unit": _series_unit(name, unit), "chart_type": "metric", "type": "metric",
                "available_types": ["metric"], "metric": {"label": metric.label if metric else name, "value": numeric[name][0]}}

    dates = [_date_key(label) for label in labels]
    ordered_dates = len(labels) >= 2 and all(value is not None for value in dates)
    if pairs:
        entries = []
        for current in pairs:
            base = current.removesuffix("_current")
            label = metric.label if metric else base
            for column, period in ((current, task.get("time_range") or "本期"),
                                   (f"{base}_comparison", task.get("comparison_time_range") or "对比期")):
                entries.append({"key": column, "name": f"{period} · {label}", "data": numeric[column]})
        kind, available = "grouped_bar", ["grouped_bar", "horizontal_bar"]
    elif dim_indices:
        entries = [{"key": name, "name": metric.label if metric and len(numeric_columns) == 1 else name,
                    "data": numeric[name]} for name in numeric_columns]
        requested = state.get("chart_type", "")
        share = requested == "pie" or any(word in question for word in ("占比", "构成", "份额"))
        values = entries[0]["data"]
        shares_ok = (share and len(entries) == 1 and 2 <= len(labels) <= 7
                     and all(value is not None and value >= 0 for value in values) and sum(values) > 0)
        ranked = task.get("analysis_kind") == "ranking" or re.search(r"排名|最高|最多|前\s*\d+|top\s*\d+", question, re.I)
        if len(entries) > 1:
            kind, available = ("line", ["line", "grouped_bar"]) if ordered_dates else ("grouped_bar", ["grouped_bar"])
        elif shares_ok:
            kind, available = "pie", ["pie", "bar", "horizontal_bar"]
        elif ordered_dates:
            kind, available = "line", ["line", "bar"]
        else:
            kind = "horizontal_bar" if ranked or any(len(label) > 10 for label in labels) else "bar"
            available = ["bar", "horizontal_bar", "line"]
    else:
        return {"chart_type": "none", "reason": "结果缺少能关联多个指标的分组"}

    order = None
    if ordered_dates:
        order = sorted(range(len(labels)), key=dates.__getitem__)
    elif not pairs and ranked:
        values = entries[0]["data"]
        order = sorted(range(len(labels)), key=lambda index: (values[index] is None, -(values[index] or 0)))
    if order is not None:
        labels = [labels[index] for index in order]
        for entry in entries:
            entry["data"] = [entry["data"][index] for index in order]

    spec = {**common, "chart_type": kind, "type": kind, "available_types": available,
            "labels": labels, **_bind_views(entries, unit)}
    if not pairs:
        spec.update({
            "x_axis": {"field": columns[dim_indices[0]], "name": columns[dim_indices[0]]},
            "y_axis": {"field": numeric_columns[0], "name": entries[0]["name"]},
            "values": entries[0]["data"],
        })
    return spec


def _traffic_chart_spec(task: dict, rows: list) -> dict:
    if not rows:
        return {"chart_type": "none", "reason": "统计窗口没有已完成观察的结果"}
    title = f"{task['time_range']} {task['metrics'][0]}"
    if task["traffic_metric"] == "funnel":
        if task["dimensions"]:
            return {
                "title": title + " · 渠道对比", "unit": "%", "chart_type": "grouped_bar", "type": "grouped_bar",
                "available_types": ["grouped_bar", "horizontal_bar"], "labels": [row[0] for row in rows],
                "series": [
                    {"key": "conversion", "name": "转化率", "data": [_number(row[-2]) for row in rows]},
                    {"key": "drop", "name": "流失率", "data": [_number(row[-1]) for row in rows]},
                ],
            }
        return {
            "title": title, "unit": "会话", "chart_type": "funnel", "type": "funnel",
            "available_types": ["funnel"], "stages": [
                {"name": row[0], "count": row[1], "rate": _number(row[2]), "lost": row[3], "drop": _number(row[4])}
                for row in rows
            ],
        }

    views = []
    for index, key, label, unit in (
        (4, "cac", "获客成本", "元/人"), (5, "roas", "广告投入产出比", "倍"),
        (1, "spend", "广告花费", "元"), (2, "paid", "归因支付金额", "元"),
    ):
        views.append({"key": key, "label": label, "unit": unit, "series": [
            {"key": "marketing", "name": label, "data": [_number(row[index]) for row in rows]},
        ]})
    selected = next((view for view in views if view["label"] == task["metrics"][0]), views[0])
    if task["dimensions"]:
        return {
            "title": title, "chart_type": "horizontal_bar", "type": "horizontal_bar",
            "available_types": ["horizontal_bar", "bar"], "labels": [row[0] for row in rows],
            "views": [selected, *(view for view in views if view is not selected)],
            "unit": selected["unit"], "series": selected["series"],
        }
    return {
        "title": title, "unit": selected["unit"], "chart_type": "metric", "type": "metric",
        "available_types": ["metric"],
        "metric": {"label": selected["label"], "value": selected["series"][0]["data"][0]},
    }


def _customer_chart_spec(task: dict, columns: list, rows: list) -> dict:
    kind = task["customer_metric"]
    mode = task["customer_mode"]
    title = f"{task['time_range']} {task['metrics'][0]}"
    if not rows:
        return {"chart_type": "none", "reason": "统计窗口没有结果"}
    if kind == RETENTION:
        cohorts = list(dict.fromkeys(row[0] for row in rows))
        return {
            "title": title, "unit": "%", "chart_type": "heatmap", "type": "heatmap",
            "available_types": ["heatmap"], "cohorts": cohorts,
            "months": ["第 1 月", "第 2 月", "第 3 月"],
            "cells": [
                {"cohort": row[0], "offset": row[1], "size": row[2], "returned": row[3], "rate": _number(row[4])}
                for row in rows
            ],
        }
    if kind == SEGMENTS:
        labels = [row[0] for row in rows]
        views = [
            {"key": "buyers", "label": "购买人数", "unit": "人", "series": [
                {"key": "new", "name": "新客", "data": [row[1] for row in rows]},
                {"key": "returning", "name": "老客", "data": [row[2] for row in rows]},
            ]},
            {"key": "paid", "label": "支付金额", "unit": "元", "series": [
                {"key": "new", "name": "新客", "data": [_number(row[3]) for row in rows]},
                {"key": "returning", "name": "老客", "data": [_number(row[4]) for row in rows]},
            ]},
        ]
        return {
            "title": title, "chart_type": "grouped_bar", "type": "grouped_bar",
            "available_types": ["grouped_bar", "horizontal_bar"], "labels": labels,
            "views": views, "unit": views[0]["unit"], "series": views[0]["series"],
        }
    if kind == REPEAT:
        field = "repeat_count" if task["metrics"][0] == "复购人数" else "repeat_rate"
        unit = "人" if field == "repeat_count" else "%"
    else:
        field, unit = ("buyer_count", "人") if kind == BUYERS else ("churned", "人")
    values = [_number(row[columns.index(field)]) for row in rows]
    if mode != "trend" and not task.get("dimensions"):
        return {
            "title": title, "unit": unit, "chart_type": "metric", "type": "metric",
            "available_types": ["metric"], "metric": {"label": task["metrics"][0], "value": values[0]},
        }
    chart_type = "line" if mode == "trend" else "horizontal_bar"
    return {
        "title": title, "unit": unit, "chart_type": chart_type, "type": chart_type,
        "available_types": [chart_type], "labels": [row[0] for row in rows],
        "series": [{"key": field, "name": task["metrics"][0], "data": values}],
    }


def _operations_chart_spec(task: dict, rows: list) -> dict:
    mode = task["operation_metric"]
    label = task["metrics"][0]
    title = " ".join(part for part in (task["time_range"], task["warehouse"], task["product"], label) if part)
    if mode == "today":
        return {"chart_type": "none", "reason": "用表格查看缺货和缺快照状态"}
    units = {"rank": "天", "stock_trend": "件", "speed": "小时", "shipping_trend": "小时",
             "sla": "%", "backlog": "笔", "delivery": "%"}
    unit = units[mode]
    if mode in ("backlog", "delivery") and not task["dimensions"]:
        value = _number(rows[0][0]) if rows else None
        if value is None:
            return {"chart_type": "none", "reason": "无可计算的指标"}
        return {"title": title, "unit": unit, "chart_type": "metric", "type": "metric",
                "available_types": ["metric"], "metric": {"label": label, "value": value}}

    labels = [str(row[0]) for row in rows]
    series = [{"key": mode, "name": label, "data": [_number(row[1]) for row in rows]}]
    if not any(value is not None for value in series[0]["data"]):
        return {"chart_type": "none", "reason": "无可计算的指标"}
    if mode == "sla":
        kind = "grouped_bar"
        series.append({"key": "late_rate", "name": "48小时超时率", "data": [_number(row[2]) for row in rows]})
        available = ["grouped_bar", "horizontal_bar"]
    elif mode in ("shipping_trend", "stock_trend"):
        kind, available = "line", ["line", "bar"]
    else:
        kind, available = "horizontal_bar", ["horizontal_bar", "bar"]
    return {"title": title, "unit": unit, "chart_type": kind, "type": kind,
            "available_types": available, "labels": labels, "series": series, "dimension": task["dimensions"][0]}
