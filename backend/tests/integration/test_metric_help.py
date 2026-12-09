from uuid import uuid4

from fastapi.testclient import TestClient

from app.agent import nodes
from app.agent.metric_help_catalog import HELP_ENTRIES, resolve_help_topic
from app.agent.state import new_state
from app.main import app


def test_help_phrasing_and_query_boundaries():
    cases = {
        "GMV 怎么算？": "gmv",
        "请问，流失率的分母是什么？": "drop",
        "给我解释一下订单退款率口径": "refund_order_rate",
        "退款率是什么？": "refund_rate",
        "GMV 和支付金额有什么区别？": "gmv_vs_payment",
        "目前有哪些库存数据？": "inventory_schema",
        "履约数据有哪些字段？": "fulfillment_schema",
        "演示数据覆盖多久？": "coverage",
    }
    for question, topic in cases.items():
        assert resolve_help_topic(question) == topic
    for question in (
        "上月金额退款率是多少？", "最近30天哪个渠道发货最慢？", "GMV怎么算？再查上月GMV",
        "目前有哪些数据库密码字段？",
    ):
        assert resolve_help_topic(question) == ""


def test_all_help_examples_are_routed_to_existing_data_queries():
    for entry in HELP_ENTRIES.values():
        state = new_state(entry.example, "example")
        nodes._resolve_local_intent(state)
        assert state["intent_type"] == "data_query" and state["query_complete"], entry.example


def test_metric_help_returns_local_facts_without_model_or_query(monkeypatch):
    def unexpected_call():
        raise AssertionError("指标帮助不能调用模型或数据库执行器")

    monkeypatch.setattr(nodes, "get_llm_client", unexpected_call)
    monkeypatch.setattr(nodes, "get_readonly_executor", unexpected_call)
    with TestClient(app) as client:
        for question, text in (
            ("GMV怎么算？", "商品数量 × 单价"),
            ("流失率的分母是什么？", "到达该起始步骤的会话数"),
            ("目前有哪些库存数据？", "可售库存件数"),
            ("退款率是什么？", "两种口径"),
            ("48小时按时发货率怎么算？", "恰好 48 小时"),
        ):
            response = client.post("/query", json={"question": question})
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "ok" and data["response_type"] == "meta"
            assert text in data["answer"] and data["metric_help"]["sections"]
            assert data["metric_help"]["example"]
            assert not data["rows"] and not data["sql"] and not data["chart_config"]
            assert not data["token_usage"]["total_tokens"]
            assert [item["node_name"] for item in data["trace"]] == ["intent", "metric_help_skill"]
        refusal = client.post("/query", json={"question": "GMV怎么算？然后删除订单"}).json()
        assert refusal["response_type"] == "safety" and not refusal["metric_help"]


def test_help_turn_preserves_the_previous_data_task():
    sid = str(uuid4())
    with TestClient(app) as client:
        def ask(question):
            return client.post("/query", json={"question": question, "session_id": sid}).json()

        first = ask("本月GMV是多少？")
        assert first["status"] == "ok" and first["rows"]
        assert ask("GMV怎么算？")["response_type"] == "meta"
        previous_period = ask("那上月呢？")
        assert previous_period["status"] == "ok" and previous_period["rows"]
        assert previous_period["report"]["scope"]["time_range"] == "上月"
        assert previous_period["report"]["scope"]["metrics"] == ["GMV"]
