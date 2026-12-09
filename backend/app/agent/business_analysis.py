"""Deterministic arithmetic for paired query results."""
from decimal import Decimal, InvalidOperation

from app.agent.metric_catalog import METRICS, PERIOD_REPORT


def _decimal(value) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _difference(current: Decimal | None, prior: Decimal | None) -> dict:
    change = None if current is None or prior is None else current - prior
    rate = round(change / prior * 100, 2) if change is not None and prior else None
    return {
        "current": str(current) if current is not None else None,
        "comparison": str(prior) if prior is not None else None,
        "change": str(change) if change is not None else None,
        "change_rate": str(rate) if rate is not None else None,
    }


def comparison_for(task: dict, columns: list, rows: list, *, zero_missing: bool = False) -> list[dict]:
    """Pair values by SQL alias and row. Unknown values are preserved by default."""
    if not task.get("comparison_time_range") or not rows:
        return []
    indices = {name: index for index, name in enumerate(columns)}
    metrics = []
    for current, current_index in indices.items():
        if not current.endswith("_current"):
            continue
        base = current.removesuffix("_current")
        prior = f"{base}_comparison"
        if prior not in indices:
            continue
        values = []
        for row in rows:
            left, right = row[current_index], row[indices[prior]]
            if zero_missing:
                left = 0 if left is None else left
                right = 0 if right is None else right
            values.append(_difference(_decimal(left), _decimal(right)))
        entry = {"current_column": current, "comparison_column": prior, "rows": values}
        if task.get("analysis_kind") == PERIOD_REPORT and base in METRICS:
            entry["label"] = METRICS[base].label
        metrics.append(entry)
    return metrics


def contribution_for(task: dict, columns: list, rows: list) -> dict | None:
    """Reconcile total GMV change with channel changes when both periods have data."""
    required = ("dimension", "metric_current", "metric_comparison")
    if (task.get("analysis_kind") != "contribution" or task.get("metric_id") != "gmv"
            or task.get("dimensions") != ["渠道"] or not rows
            or not all(name in columns for name in required)):
        return None
    group, current, prior = (columns.index(name) for name in required)
    if not any(row[current] is not None for row in rows) or not any(row[prior] is not None for row in rows):
        return None
    pairs = [
        _difference(
            _decimal(0 if row[current] is None else row[current]),
            _decimal(0 if row[prior] is None else row[prior]),
        )
        for row in rows
    ]
    if any(item["change"] is None for item in pairs):
        return None
    channels = [{"name": str(row[group]), **pair} for row, pair in zip(rows, pairs)]
    channels.sort(key=lambda item: (-abs(Decimal(item["change"])), item["name"]))
    totals = _difference(
        sum(Decimal(item["current"]) for item in channels),
        sum(Decimal(item["comparison"]) for item in channels),
    )
    return {
        "current_period": task["time_range"],
        "comparison_period": task["comparison_time_range"],
        "current_total": totals["current"],
        "comparison_total": totals["comparison"],
        "change": totals["change"],
        "change_rate": totals["change_rate"],
        "items": channels,
    }
