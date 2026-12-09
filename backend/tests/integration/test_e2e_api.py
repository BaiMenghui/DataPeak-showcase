"""端到端（E2E）API 测试（P2-4 作品集增强）。

从 FastAPI /query 接口出发，走完整链路：
HTTP 请求 → API 参数校验 → Agent 工作流（意图→规划→读Schema→生成SQL）
→ SQLGuard 安全校验 → 只读执行 → Pandas 分析 → 响应组装。

LLM 用 Mock（稳定/快速/零成本），SQLGuard 与数据库保持真实。
标记 @pytest.mark.e2e，与单元测试、真实模型集成测试分开统计。
CI 可运行（不依赖真实模型，仅需 PostgreSQL 服务容器）。
"""
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.agent import nodes as nodes_mod
from app.agent import report_skill as report_mod
from app.llm.client import LLMError
from app.main import app
from app.services import nl2sql as nl2sql_mod


class MockLLMClient:
    """模拟大模型客户端：按 system prompt 关键词返回预设 JSON。"""

    def __init__(
        self,
        intent=None,
        sql="SELECT region, COUNT(*) AS cnt FROM users GROUP BY region",
        report=None,
    ):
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
            "conclusion": "各地区用户数已统计",
            "insights": ["可能值得关注"],
            "recommendations": ["建议进一步分析"],
            "limitations": ["数据范围有限"],
        }
        self.calls = []

    def chat(self, messages, json_mode=False):
        self.calls.append(messages[0]["content"] if messages else "")
        system = messages[0]["content"] if messages else ""
        if "意图识别" in system:
            data = self.intent
        elif "报告" in system:
            data = self.report
        else:
            data = {"sql": self.sql, "explanation": "mock"}
        return {"content": json.dumps(data, ensure_ascii=False), "json": data}


@pytest.fixture
def mock_llm(monkeypatch):
    """用同一 Mock LLM 覆盖路由、SQL 生成和报告。"""
    client = MockLLMClient()

    def _fake_client():
        return client

    monkeypatch.setattr(nodes_mod, "get_llm_client", _fake_client)
    monkeypatch.setattr(report_mod, "get_llm_client", _fake_client)
    monkeypatch.setattr(nl2sql_mod, "get_llm_client", _fake_client)
    monkeypatch.setattr(nl2sql_mod, "_service", None)
    return client


@pytest.fixture
def client():
    """TestClient：触发 lifespan（配置校验 + schema 门禁），需真实数据库。"""
    with TestClient(app) as c:
        yield c


@pytest.mark.e2e
def test_health_endpoint(client):
    """GET /health 返回 ok + 数据库 up。"""
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["database"] == "up"


@pytest.mark.e2e
def test_root_endpoint(client):
    """GET / 返回服务信息。"""
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.json()["service"] == "DataPeak"


@pytest.mark.e2e
def test_query_full_chain(client, mock_llm):
    """POST /query 完整链路：表格 + ChartSpec + 追踪 + 可观测性字段。"""
    resp = client.post("/query", json={"question": "各地区用户数是多少？"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["response_type"] == data["intent_type"] == "data_query"
    assert data["columns"], "应返回表格列"
    assert data["rows"], "应返回查询结果行"
    # ChartSpec（P2-1）
    assert data["chart_config"]["chart_type"] in ("bar", "line", "pie", "none")
    # 可观测性（P2-2）
    assert "trace" in data and data["trace"]
    assert "token_usage" in data
    assert "total_duration_ms" in data
    assert "report_assembly_duration_ms" in data["duration_breakdown"]
    assert data["report"]["result"]["row_count"] == len(data["rows"])
    assert data["report"]["narrative_source"] == "model"
    assert any(item["node_name"] == "report_skill" for item in data["trace"])


@pytest.mark.e2e
def test_model_rewrites_questions_before_fixed_catalog_runs(client, mock_llm):
    mock_llm.intent = {
        "intent_type": "data_query", "confidence": "high", "complete": True,
        "standard_question": "查询上个月华东销量前五的商品",
        "analysis_kind": "ranking", "metrics": ["销量"], "dimensions": ["商品"],
        "time_range": "上个月", "limit": 5,
    }
    session = str(uuid4())
    data = client.post("/query", json={
        "question": "上个月华东哪几样货走量最大，挑五个给我", "session_id": session,
    }).json()
    assert data["status"] == "ok"
    assert data["standard_question"] == "统计期为上个月，筛选地区=华东，按商品分组，统计销量并按销量降序取前5名。"
    assert "u.region = '华东'" in data["sql"] and "LIMIT 5" in data["sql"]
    assert len(mock_llm.calls) == 1

    mock_llm.intent = {
        "intent_type": "data_query", "confidence": "high", "complete": True,
        "standard_question": "按成交额重新排序", "changes": {"region": "", "metric": "GMV"},
    }
    changed = client.post("/query", json={
        "question": "各地一起算，还是这几名，不过按成交额排", "session_id": session,
    }).json()
    assert changed["status"] == "ok"
    assert changed["standard_question"] == "统计期为上个月，按商品分组，统计GMV并按GMV降序取前5名。"
    assert changed["report"]["scope"]["filters"] == []
    assert "SUM(i.quantity * i.unit_price)" in changed["sql"]
    assert "u.region" not in changed["sql"] and "LIMIT 5" in changed["sql"]
    assert len(mock_llm.calls) == 2


@pytest.mark.e2e
def test_model_rewrite_reaches_nl2sql_when_no_catalog_template(client, mock_llm):
    mock_llm.intent["standard_question"] = "按地区统计当前用户档案中的用户数量。"
    mock_llm.intent["metrics"] = ["用户数"]
    original = mock_llm.chat
    requests = []

    def capture(messages, json_mode=False):
        requests.append(messages)
        return original(messages, json_mode)

    mock_llm.chat = capture
    data = client.post("/query", json={"question": "有没有各地用户分布人数？"}).json()
    assert data["status"] == "ok"
    assert data["standard_question"] == mock_llm.intent["standard_question"]
    assert requests[1][-1]["content"].startswith(data["standard_question"])
    assert "结构化任务" in requests[1][-1]["content"]


@pytest.mark.e2e
def test_refund_scope_clarification_keeps_period(client, mock_llm):
    session = str(uuid4())
    pending = client.post("/query", json={
        "question": "上个月退款率", "session_id": session,
    }).json()
    assert pending["status"] == "clarification" and not pending["sql"]
    assert pending["clarification_options"] == ["金额退款率", "订单退款率"]
    result = client.post("/query", json={"question": "金额退款率", "session_id": session}).json()
    assert result["status"] == "ok"
    assert result["report"]["scope"]["time_range"] == "上个月"
    assert result["standard_question"] == "统计期为上个月，统计金额退款率。"
    assert mock_llm.calls == []


@pytest.mark.e2e
def test_query_clarification(client, monkeypatch):
    """模糊问题触发追问，返回 clarification 状态，不生成 SQL。"""
    c = MockLLMClient(intent={
        "intent_type": "data_query", "confidence": "high",
        "metrics": [], "dimensions": [], "time_range": "",
        "filters": [], "complete": False, "missing": "缺少时间范围",
        "chart_type": "bar",
    })
    monkeypatch.setattr(nodes_mod, "get_llm_client", lambda: c)
    monkeypatch.setattr(nl2sql_mod, "get_llm_client", lambda: c)
    monkeypatch.setattr(nl2sql_mod, "_service", None)

    resp = client.post("/query", json={"question": "看看表现"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "clarification"
    assert data["intent_type"] == "data_query"
    assert data["response_type"] == "clarification"
    assert data["sql"] == ""


@pytest.mark.e2e
def test_query_reject_dangerous_sql(client, monkeypatch):
    """危险 SQL 被 SQLGuard 拒绝，返回 rejected 状态，不执行。"""
    c = MockLLMClient(sql="DELETE FROM users")
    monkeypatch.setattr(nodes_mod, "get_llm_client", lambda: c)
    monkeypatch.setattr(nl2sql_mod, "get_llm_client", lambda: c)
    monkeypatch.setattr(nl2sql_mod, "_service", None)

    resp = client.post("/query", json={"question": "查询用户"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "rejected"
    assert data["sql_valid"] is False
    assert data["rejection_reason"]
    assert data["intent_type"] == "data_query"
    assert any(item["node_name"] == "sql_gen" for item in data["trace"])


@pytest.mark.parametrize(
    ("question", "intent_type", "status", "answer_fragment"),
    [
        ("你能干什么？", "meta", "ok", "模拟电商数据库"),
        ("给我讲个笑话", "unsupported", "ok", "只支持电商经营数据"),
        ("删除订单", "safety", "rejected", "只支持读取授权的业务数据"),
        ("先查看订单，再修改订单", "safety", "rejected", "无法修改数据库"),
    ],
)
def test_router_non_data_responses(monkeypatch, question, intent_type, status, answer_fragment):
    model = MockLLMClient(intent={
        "intent_type": intent_type, "confidence": "high", "complete": True,
        "ignored": "非数据意图附带的额外模型字段",
    })
    monkeypatch.setattr(nodes_mod, "get_llm_client", lambda: model)

    # 本组测试只走请求处理，不执行应用启动时的数据库 schema 检查。
    response = TestClient(app).post("/query", json={"question": question})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == status
    assert data["intent_type"] == data["response_type"] == intent_type
    assert answer_fragment in data["answer"]
    assert not data["sql"] and not data["rows"] and not data["chart_config"]
    assert [item["node_name"] for item in data["trace"]] == ["intent", "respond_to_intent"]
    if intent_type == "safety":
        assert "reason=local_write_request" in data["trace"][0]["summary"]
        assert not model.calls
    else:
        assert len(model.calls) == 1


@pytest.mark.parametrize(
    ("model_output", "reason"),
    [
        (None, "invalid_output"),
        ({"complete": True, "metrics": ["GMV"]}, "invalid_output"),
        ({"intent_type": "unknown", "complete": False}, "invalid_output"),
        ({"intent_type": "data_query", "complete": "true", "metrics": ["GMV"]}, "invalid_output"),
        ({"intent_type": "data_query", "complete": True, "metrics": ["GMV"], "missing": "缺少时间"}, "invalid_output"),
        ({"intent_type": "data_query", "complete": True, "metrics": ["  "]}, "invalid_output"),
        ({
            "intent_type": "data_query", "confidence": "low", "complete": False,
        }, "low_confidence"),
        (LLMError("响应含敏感信息", kind="timeout"), "timeout"),
    ],
)
def test_router_clarifies_without_generating_sql(monkeypatch, model_output, reason):
    class RouterModel:
        def chat(self, messages, json_mode=False):
            if isinstance(model_output, LLMError):
                raise model_output
            output = model_output
            if isinstance(output, dict) and "intent_type" in output:
                output = {"confidence": "high", **output}
            return {"json": output}

    monkeypatch.setattr(nodes_mod, "get_llm_client", RouterModel)
    response = TestClient(app).post("/query", json={"question": "先介绍一下你，再查 GMV"})
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == data["response_type"] == "clarification"
    assert data["intent_type"] is None
    assert data["sql"] == ""
    assert [item["node_name"] for item in data["trace"]] == ["intent", "clarify"]
    assert f"reason={reason}" in data["trace"][0]["summary"]
    assert "响应含敏感信息" not in response.text


@pytest.mark.e2e
def test_query_empty_question_rejected(client):
    """空问题被输入校验拒绝（400）。"""
    resp = client.post("/query", json={"question": "   "})
    assert resp.status_code == 400


@pytest.mark.e2e
def test_query_too_long_rejected(client):
    """超长问题（>500 字）被输入校验拒绝（400，P1-5）。"""
    resp = client.post("/query", json={"question": "问" * 501})
    assert resp.status_code == 422  # Pydantic Field 校验失败返回 422
