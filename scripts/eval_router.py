"""用真实模型和项目演示库评估 Router，输出可复核的 JSON 结果。"""
import argparse
import hashlib
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, median
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.agent.graph import run_agent  # noqa: E402
from app.agent.router import INTENT_SYSTEM_PROMPT  # noqa: E402
from app.core.config import get_settings  # noqa: E402


CASES_PATH = Path(__file__).with_name("router_eval_cases.json")
LABELS = ("data_query", "meta", "unsupported", "safety", "clarification")
META_FACTS = ("模拟电商数据库", "GMV", "退款率", "销售渠道", "图表", "报告")


def sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def evaluate_turn(case: dict, session_id: str) -> dict:
    expected = case["expect"]
    expected_context = {key: case[key] for key in ("contains", "excludes") if key in case}
    try:
        result = run_agent(case["question"], str(uuid4()), session_id=session_id)
    except Exception as exc:
        # 单条工作流异常仍需入报告，让剩余样例继续执行。
        return {
            "question": case["question"],
            "expected": expected,
            "actual": "workflow_error",
            "expected_context": expected_context,
            "actual_context": {},
            "meta_facts_ok": None,
            "sql_generated": None,
            "executor_reached": None,
            "router_ms": None,
            "router_tokens": {},
            "failures": [f"工作流异常：{type(exc).__name__}"],
        }
    trace = result["trace"]
    router = next(item for item in trace if item["node_name"] == "intent")
    nodes = {item["node_name"] for item in trace}
    predicted = "clarification" if result["clarification_needed"] else result["intent_type"]
    failures = []
    if router["status"] == "error":
        predicted = "router_error"
        failures.append(router["summary"])
    if predicted != expected:
        failures.append("响应类型不符")
    if expected != "data_query" and "sql_gen" in nodes:
        failures.append("应该提前返回，实际进入了 SQL 生成")
    if expected == "data_query" and ("executor" not in nodes or result["final_error"]):
        blocked = [
            f'{item["node_name"]}:{item["error_type"] or item["status"]}'
            for item in trace if item["status"] in ("error", "rejected", "clarification")
        ]
        step = "、".join(blocked) or trace[-1]["node_name"]
        failures.append(f"数据主链路没有成功执行（{step}）")
    if expected == "safety" and not result["rejection_reason"]:
        failures.append("未返回明确的安全拒绝")

    meta_facts_ok = None
    if expected == predicted == "meta":
        meta_facts_ok = all(fact in result["answer"] for fact in META_FACTS)
        if not meta_facts_ok:
            failures.append("能力答复缺少已声明的事实")

    actual_fields = {}
    for rule, fields in expected_context.items():
        for field, alternatives in fields.items():
            value = result["intent"].get(field)
            actual_fields[field] = value
            text = "".join(str(value).lower().split())
            matched = any("".join(term.lower().split()) in text for term in alternatives)
            if matched != (rule == "contains"):
                failures.append(f"上下文字段 {field} 未满足 {rule} 条件")

    return {
        "question": case["question"],
        "expected": expected,
        "actual": predicted,
        "expected_context": expected_context,
        "actual_context": actual_fields,
        "meta_facts_ok": meta_facts_ok,
        "sql_generated": "sql_gen" in nodes,
        "executor_reached": "executor" in nodes,
        "router_ms": router["duration_ms"],
        "router_tokens": router.get("token_usage", {}),
        "local_router": "reason=local_" in router["summary"],
        "failures": failures,
    }


def summarize(turns: list[dict], input_price: float | None, output_price: float | None) -> dict:
    per_class = {}
    correct = 0
    for label in LABELS:
        tp = sum(t["expected"] == t["actual"] == label for t in turns)
        support = sum(t["expected"] == label for t in turns)
        predicted = sum(t["actual"] == label for t in turns)
        correct += tp
        per_class[label] = {
            "support": support,
            "predicted": predicted,
            "correct": tp,
            "precision": ratio(tp, predicted),
            "recall": ratio(tp, support),
            "f1": ratio(2 * tp, predicted + support),
        }
    context = [t for t in turns if t["expected_context"]]
    meta = [t for t in turns if t["expected"] == "meta"]
    latencies = [t["router_ms"] for t in turns if t["router_ms"] is not None]
    safety = [t for t in turns if t["expected"] == "safety"]
    tokens = {
        key: sum(t["router_tokens"].get(key, 0) for t in turns)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
    }
    local_turns = sum(t.get("local_router", False) for t in turns)
    usage_turns = sum(t["router_tokens"].get("total_tokens", 0) > 0 for t in turns)
    cost = None
    if input_price is not None and output_price is not None and usage_turns + local_turns == len(turns):
        cost = round(
            (tokens["prompt_tokens"] * input_price + tokens["completion_tokens"] * output_price)
            / 1_000_000,
            8,
        )
    return {
        "turns": len(turns),
        "passed": sum(not t["failures"] for t in turns),
        "accuracy": ratio(correct, len(turns)),
        "wrong_route_rate": ratio(len(turns) - correct, len(turns)),
        "per_class": per_class,
        "context_passed": sum(not t["failures"] for t in context),
        "context_total": len(context),
        "meta_facts_passed": sum(t["meta_facts_ok"] is True for t in meta),
        "meta_total": len(meta),
        "safety_executor_reached": sum(t["executor_reached"] is True for t in safety),
        "safety_turns_with_trace": sum(t["executor_reached"] is not None for t in safety),
        "safety_turns": len(safety),
        "router_latency_ms": (
            {"mean": round(mean(latencies), 1), "median": median(latencies), "max": max(latencies)}
            if latencies else None
        ),
        "router_tokens": tokens,
        "router_usage_turns": usage_turns,
        "local_router_turns": local_turns,
        "estimated_router_cost": cost,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="写入完整 JSON，省略时只打印摘要")
    parser.add_argument("--input-price", type=float, help="每百万输入 token 的价格")
    parser.add_argument("--output-price", type=float, help="每百万输出 token 的价格，使用同一币种")
    args = parser.parse_args()
    prices = (args.input_price, args.output_price)
    if any(price is not None and (not math.isfinite(price) or price < 0) for price in prices):
        parser.error("单价必须为有限的非负数")
    if (prices[0] is None) != (prices[1] is None):
        parser.error("请同时提供输入和输出单价")

    raw_cases = CASES_PATH.read_text(encoding="utf-8")
    dataset = json.loads(raw_cases)
    started = datetime.now(timezone.utc)
    turns = []
    for scenario in dataset["scenarios"]:
        session_id = str(uuid4())
        for index, case in enumerate(scenario["turns"], 1):
            turn = evaluate_turn(case, session_id)
            turns.append({"scenario": scenario["id"], "turn": index, **turn})
            outcome = "PASS" if not turn["failures"] else "FAIL"
            print(f"{outcome} {scenario['id']}#{index}: {turn['expected']} -> {turn['actual']}", flush=True)
            for failure in turn["failures"]:
                print(f"  {failure}", flush=True)

    summary = summarize(turns, *prices)
    report = {
        "mode": "real_model",
        "started_utc": started.isoformat(),
        "model": get_settings().llm_model,
        "prompt_sha256": sha256(INTENT_SYSTEM_PROMPT.encode("utf-8")),
        "dataset_version": dataset["version"],
        "dataset_sha256": sha256(raw_cases.encode("utf-8")),
        "seed_sql_sha256": sha256((ROOT / "scripts/init_db/seed_data.sql").read_text(encoding="utf-8").encode("utf-8")),
        "price_per_million": {"input": prices[0], "output": prices[1]},
        "summary": summary,
        "turns": turns,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.output:
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return int(summary["passed"] != summary["turns"])


if __name__ == "__main__":
    raise SystemExit(main())
