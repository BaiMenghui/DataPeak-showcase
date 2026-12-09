"""验证评测统计能区分误分类、执行失败和未观测数据。"""
from pathlib import Path


def test_router_summary_separates_classification_and_context(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    from scripts.eval_router import summarize

    base = {
        "expected_context": {},
        "meta_facts_ok": None,
        "executor_reached": False,
        "router_ms": 10.0,
        "router_tokens": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        "failures": [],
    }
    turns = [
        {**base, "expected": "meta", "actual": "meta", "meta_facts_ok": True},
        {**base, "expected": "clarification", "actual": "meta", "failures": ["类型错误"]},
        {
            **base, "expected": "data_query", "actual": "data_query", "executor_reached": True,
            "expected_context": {"contains": {"time_range": ["上周"]}}, "failures": ["时间继承错误"],
        },
        {
            **base, "expected": "safety", "actual": "workflow_error", "executor_reached": None,
            "router_ms": None, "router_tokens": {}, "failures": ["工作流异常"],
        },
    ]

    summary = summarize(turns, 1.0, 2.0)
    assert summary["accuracy"] == 0.5
    assert summary["wrong_route_rate"] == 0.5
    assert summary["per_class"]["meta"]["precision"] == 0.5
    assert summary["per_class"]["meta"]["recall"] == 1.0
    assert summary["per_class"]["meta"]["f1"] == 0.6667
    assert summary["context_passed"] == 0
    assert summary["context_total"] == 1
    assert summary["passed"] == 1
    assert summary["meta_facts_passed"] == 1
    assert summary["safety_executor_reached"] == 0
    assert summary["safety_turns_with_trace"] == 0
    assert summary["estimated_router_cost"] is None
    assert summarize(turns[:3], 1.0, 2.0)["estimated_router_cost"] == 0.0006
