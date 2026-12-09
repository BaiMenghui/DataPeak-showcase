"""Agent 集成测试（Mock LLM，不依赖真实模型，P3-1）。

用 Mock 大模型客户端替换 get_llm_client，验证 Agent 的路由逻辑：
完整链路、追问、拒绝。SQLGuard 与只读执行器保持真实（纯逻辑 + 数据库），
仅模型调用被 mock，使测试稳定、快速、零成本。
"""
import json

import pytest

from app.agent.graph import run_agent
from app.agent import graph as graph_mod
from app.agent import nodes as nodes_mod
from app.agent import report_skill as report_mod
from app.agent.session import SessionStore
from app.services import nl2sql as nl2sql_mod


class MockLLMClient:
    """模拟大模型客户端，根据 system prompt 关键词返回预设 JSON。"""

    def __init__(self, intent=None, sql="SELECT id, name FROM users LIMIT 3", report=None):
        self.intent = intent or {
            "intent_type": "data_query",
            "confidence": "high",
            "metrics": ["销售额"],
            "dimensions": ["地区"],
            "time_range": "最近30天",
            "filters": [],
            "complete": True,
            "missing": "",
            "chart_type": "bar",
        }
        self.sql = sql
        self.report = report or {
            "conclusion": "共 3 行数据",
            "insights": ["可能值得关注"],
            "recommendations": ["建议进一步分析"],
            "limitations": ["数据范围有限"],
        }
        self.calls = []
        self.router_messages = []
        self.sql_messages = []

    def chat(self, messages, json_mode=False):
        self.calls.append(messages[0]["content"] if messages else "")
        system = messages[0]["content"] if messages else ""
        if "意图识别" in system:
            self.router_messages = messages
            data = self.intent
        elif "报告" in system:
            data = self.report
        else:
            self.sql_messages = messages
            data = {"sql": self.sql, "explanation": "mock"}
        return {
            "content": json.dumps(data, ensure_ascii=False),
            "json": data,
            "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
        }


@pytest.fixture
def mock_llm(monkeypatch):
    """用同一 Mock LLM 覆盖路由、SQL 生成和报告。"""
    client = MockLLMClient()

    def _fake_client():
        return client

    monkeypatch.setattr(nodes_mod, "get_llm_client", _fake_client)
    monkeypatch.setattr(report_mod, "get_llm_client", _fake_client)
    monkeypatch.setattr(nl2sql_mod, "get_llm_client", _fake_client)
    # 重置 nl2sql 单例，使其用 mock client 重建
    monkeypatch.setattr(nl2sql_mod, "_service", None)
    return client


def test_full_chain_with_mock_llm(mock_llm):
    """完整链路：意图 → SQL → 校验 → 执行 → 报告（模型被 mock）。"""
    result = run_agent("测试问题", "req-mock-1")
    # 报告应生成（mock report 有 conclusion）
    assert result.get("report", {}).get("conclusion") == "共 3 行数据"
    # 应有查询结果（mock SQL 在真实数据库可执行）
    assert result.get("query_columns")
    assert result["trace"][0]["token_usage"]["total_tokens"] == 15
    assert result["token_usage"]["total_tokens"] > 15


def test_clarification_route_with_mock_llm(monkeypatch):
    """意图识别返回信息不完整 → 走追问分支，不生成 SQL。"""
    client = MockLLMClient(intent={
        "intent_type": "data_query", "confidence": "high",
        "metrics": [], "dimensions": [], "time_range": "",
        "filters": [], "complete": False, "missing": "缺少时间范围", "chart_type": "bar",
    })
    monkeypatch.setattr(nodes_mod, "get_llm_client", lambda: client)
    monkeypatch.setattr(nl2sql_mod, "get_llm_client", lambda: client)
    monkeypatch.setattr(nl2sql_mod, "_service", None)

    result = run_agent("销售额最高的是谁", "req-mock-2")
    assert result.get("answer") == "还需要补充：缺少时间范围"
    assert result.get("sql_draft") == ""  # 未生成 SQL


def test_reject_route_with_mock_llm(monkeypatch):
    """危险 SQL 被 SQLGuard 拒绝 → 走拒绝分支，不执行。"""
    client = MockLLMClient(sql="DELETE FROM users")
    monkeypatch.setattr(nodes_mod, "get_llm_client", lambda: client)
    monkeypatch.setattr(nl2sql_mod, "get_llm_client", lambda: client)
    monkeypatch.setattr(nl2sql_mod, "_service", None)

    result = run_agent("查询用户", "req-mock-3")
    assert result.get("sql_valid") is False
    assert "拒绝" in result.get("answer", "")
    assert any(item["node_name"] == "sql_gen" for item in result["trace"])


def test_router_keeps_data_context_after_meta_and_isolates_sessions(mock_llm, monkeypatch):
    store = SessionStore()
    monkeypatch.setattr(graph_mod, "get_session_store", lambda: store)
    initial_question = "上个月各地区的销售额是多少？"
    run_agent(initial_question, "first", session_id="session-a")

    mock_llm.intent = {"intent_type": "meta", "confidence": "high"}
    meta = run_agent("你能做什么？", "meta", session_id="session-a")
    assert meta["intent_type"] == "meta"
    assert not meta["sql_draft"]

    calls = len(mock_llm.calls)
    isolated = run_agent("那上周呢？", "isolated", session_id="session-b")
    assert isolated["clarification_needed"] and not isolated["sql_draft"]
    assert len(mock_llm.calls) == calls

    followup = run_agent("那上周呢？", "followup", session_id="session-a")
    assert followup["query_result"]
    assert followup["intent"]["metrics"] == ["销售额"]
    assert followup["intent"]["dimensions"] == ["地区"]
    assert followup["intent"]["time_range"] == "上周"
    assert followup["resolved_followup"]
    sql_prompt = mock_llm.sql_messages[-1]["content"]
    assert '"time_range": "上周"' in sql_prompt
    assert '"dimensions": ["地区"]' in sql_prompt
    assert "你能做什么？" not in sql_prompt


def test_router_can_use_context_from_a_clarification(mock_llm, monkeypatch):
    store = SessionStore()
    monkeypatch.setattr(graph_mod, "get_session_store", lambda: store)
    first = run_agent("退款金额是多少？", "first", session_id="refunds")
    assert first["clarification_needed"]
    assert not first["sql_draft"]

    followup = run_agent("最近7天", "followup", session_id="refunds")
    assert followup["query_result"]
    assert followup["intent"]["time_range"] == "最近7天"
    assert followup["intent"]["metrics"] == ["退款金额"]
    assert followup["query_plan"]["source"] == "catalog" and followup["sql_valid"]
    assert mock_llm.calls == []


def test_router_updates_fields_and_reuses_chart(mock_llm, monkeypatch):
    store = SessionStore()
    monkeypatch.setattr(graph_mod, "get_session_store", lambda: store)
    mock_llm.sql = "SELECT u.region, COUNT(u.id) AS cnt FROM users u GROUP BY u.region"
    session = "chart-session"
    first = run_agent("最近30天各地区销售额是多少？", "first", session_id=session)

    dimension = run_agent("按销售渠道拆分", "dimension", session_id=session)
    assert dimension["intent"]["dimensions"] == ["地区", "销售渠道"]
    assert dimension["intent"]["time_range"] == first["intent"]["time_range"]
    filtered = run_agent("只看华东地区", "filtered", session_id=session)
    assert filtered["intent"]["filters"] == ["地区=华东"]
    filtered_again = run_agent("只看华南地区", "filtered-again", session_id=session)
    assert filtered_again["intent"]["filters"] == ["地区=华南"]
    mock_llm.sql = (
        "SELECT u.region, COUNT(u.id) AS orders_current, "
        "COUNT(u.id) AS orders_comparison FROM users u GROUP BY u.region"
    )
    comparison = run_agent("和上个月比较", "comparison", session_id=session)
    assert comparison["intent"]["comparison_time_range"] == "上个月"
    assert '"comparison_time_range": "上个月"' in mock_llm.sql_messages[-1]["content"]
    assert comparison["intent"]["time_range"] == first["intent"]["time_range"]
    assert comparison["query_columns"] == ["region", "orders_current", "orders_comparison"]

    calls = len(mock_llm.calls)
    chart = run_agent("再画成条形图", "chart", session_id=session)
    assert chart["chart_reused"] and not chart["sql_draft"]
    assert chart["chart_config"]["chart_type"] == "horizontal_bar"
    assert chart["chart_config"]["series"] == comparison["chart_config"]["series"]
    assert [node["node_name"] for node in chart["trace"]] == ["intent", "reuse_chart", "visualization_skill"]
    assert len(mock_llm.calls) == calls
    assert store.get_history(session)[-1]["question"] == "和上个月比较"

    mock_llm.intent = {
        "intent_type": "data_query", "confidence": "high", "complete": True,
        "metrics": ["退款金额"], "time_range": "最近7天",
    }
    fresh = run_agent("换个问题，最近7天退款金额是多少？", "fresh", session_id=session)
    assert fresh["intent"]["metrics"] == ["退款金额"]
    assert not fresh["intent"]["dimensions"] and not fresh["intent"]["filters"]
    assert "comparison_time_range" not in fresh["intent"]
    assert "指代用的历史数据" not in mock_llm.sql_messages[-1]["content"]
    assert len(store.get_history(session)) == 1

    reset = run_agent("换个话题，那上周呢？", "reset", session_id=session)
    assert reset["clarification_needed"] and not reset["sql_draft"]
    assert not store.get_history(session)


def test_chart_followup_without_result_clarifies():
    result = run_agent("再画成柱状图", "fresh-chart")
    assert result["clarification_needed"]
    assert not result["chart_reused"] and not result["sql_draft"]


def test_comparison_with_only_one_period_retries_then_stops(mock_llm, monkeypatch):
    store = SessionStore()
    monkeypatch.setattr(graph_mod, "get_session_store", lambda: store)
    run_agent("最近30天各地区销售额是多少？", "first", session_id="compare")

    result = run_agent("和上个月比较", "comparison", session_id="compare")
    names = [item["node_name"] for item in result["trace"]]
    assert result["final_error"]
    assert names.count("sql_gen") == 2
    assert "executor" not in names
    assert "成对的 _current 和 _comparison" in mock_llm.sql_messages[0]["content"]
