from unittest.mock import Mock
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app.api import routes
from app.agent import nodes
from app.agent.metric_catalog import resolve_catalog_task
from app.agent.state import new_state
from app.api.request_ids import attach_request_id, request_id
from app.core.config import Settings
from app.core.public_demo import COOKIE, PublicDemoGate, demo_session


def test_reported_failure_correlates_with_backend_request(caplog):
    app = FastAPI()
    app.middleware("http")(attach_request_id)

    @app.get("/agent-error")
    def agent_error(request: Request):
        return routes.query_payload(
            {"intent": {}, "final_error": True, "sql_draft": "private draft"},
            public_demo=True, identifier=request_id(request),
        )

    @app.get("/unexpected-error")
    def unexpected_error():
        raise ValueError("private exception message")

    with TestClient(app) as client:
        generated = client.get("/agent-error", headers={"X-Request-ID": "client-controlled"})
        identifier = generated.headers["X-Request-ID"]
        assert UUID(hex=identifier).hex == identifier
        assert generated.json()["incident_id"] == identifier
        assert "private" not in generated.text

        unexpected = client.get("/unexpected-error")
        assert unexpected.status_code == 500
        identifier = unexpected.headers["X-Request-ID"]
        assert f"request_id={identifier} | unhandled_error=ValueError" in caplog.text
        assert "private exception message" not in caplog.text + unexpected.text


def test_model_test_mode_requires_login_and_preserves_demo_fallback(monkeypatch, tmp_path):
    config = Settings(public_demo=True, public_model_enabled=True, llm_api_key="test-key",
                      llm_base_url="https://model.example/v1", llm_model="test-model",
                      public_demo_origin="https://demo.example", public_demo_signing_key="a" * 48,
                      postgres_db="datapeak_public_demo", postgres_password="test-admin-password",
                      db_readonly_password="test-readonly-password", account_db_path=tmp_path / "accounts.db")
    assert any("强制登录" in error for error in config.validate_environment())
    config.login_required = True
    assert config.validate_environment() == []
    monkeypatch.setattr(nodes, "get_settings", lambda: config)
    client = Mock()
    client.chat.return_value = {"json": {"intent_type": "meta", "confidence": "high"}}
    monkeypatch.setattr(nodes, "get_llm_client", lambda: client)
    result = nodes.identify_intent(new_state("你具备怎样的能力？", "test"))
    assert result["intent_type"] == "meta"
    client.chat.assert_called_once()
    config.public_model_enabled = False
    result = nodes.identify_intent(new_state("你具备怎样的能力？", "test"))
    assert result["intent_type"] == "unsupported"
    client.chat.assert_called_once()


def test_product_ranking_accepts_screenshot_wording_and_explicit_count():
    task = resolve_catalog_task("进30天销量最高的产品")
    assert task == {"metric_id": "units_sold", "metrics": ["销量"], "dimensions": ["商品"], "filters": [],
                    "time_range": "近30天", "analysis_kind": "ranking", "limit": 1}
    assert resolve_catalog_task("最近30天销量最高的5个商品是什么？")["limit"] == 5


def test_session_token_is_signed(monkeypatch):
    monkeypatch.setattr("app.core.public_demo.time.time", lambda: 1000)
    session, token = demo_session("", "demo-key")
    assert token is not None
    assert demo_session(token, "demo-key") == (session, None)
    assert demo_session(token, "different-key")[0] != session
    monkeypatch.setattr("app.core.public_demo.time.time", lambda: 2800)
    assert demo_session(token, "demo-key")[0] != session


def test_public_query_uses_signed_browser_session_and_hides_debug_output(monkeypatch):
    url = "https://demo.example"
    monkeypatch.setattr(routes, "settings", Settings(public_demo=True, public_demo_origin=url,
                                                    public_demo_signing_key="a" * 48))
    gate = PublicDemoGate(per_session=2, total=5, concurrency=1)
    monkeypatch.setattr(routes, "get_public_demo_gate", lambda: gate)
    sessions = []

    def run_agent(question, request_id, *, session_id):
        sessions.append(session_id)
        return {"intent": {}, "answer": "结果", "sql_draft": "private", "trace": [{"detail": "private"}]}

    monkeypatch.setattr(routes, "run_agent", run_agent)
    app = FastAPI()
    app.include_router(routes.router)
    payload = {"question": "示例查询", "session_id": "client-controlled"}
    with TestClient(app, base_url=url) as browser, TestClient(app, base_url=url) as other_browser:
        assert browser.post("/query", json=payload).status_code == 403
        headers = {"Origin": url}
        first = browser.post("/query", json=payload, headers=headers)
        assert first.status_code == 200
        cookie = first.headers["set-cookie"]
        assert COOKIE in cookie and "Secure" in cookie and "HttpOnly" in cookie
        assert "private" not in first.text
        assert {"session_id", "sql", "trace"}.isdisjoint(first.json())
        assert browser.post("/query", json=payload, headers=headers).status_code == 200
        assert browser.post("/query", json=payload, headers=headers).status_code == 429
        assert other_browser.post("/query", json=payload, headers=headers).status_code == 200
    assert sessions[0] == sessions[1]
    assert sessions[0] != sessions[2]
    assert "client-controlled" not in sessions
