from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import AccountStore
from app.agent.metric_catalog import resolve_catalog_task
from app.api import admin, auth, feedback
from app.conversations import ConversationStore
from app.core.config import Settings
from app.core.public_demo import PublicDemoGate

ORIGIN = "https://datapeak.example"


def test_feedback_privacy_role_controls_and_lifecycle(tmp_path, monkeypatch):
    config = Settings(account_db_path=tmp_path / "accounts.sqlite3", public_demo=True,
                      public_demo_origin=ORIGIN, release_revision="test-revision")
    store = AccountStore(config.account_db_path)
    store.initialize()
    monkeypatch.setattr(auth, "get_settings", lambda: config)
    monkeypatch.setattr(feedback, "get_settings", lambda: config)
    monkeypatch.setattr(feedback, "_gate", PublicDemoGate(per_session=10, total=60, concurrency=3))
    member, member_token = store.register("member", "a test member password", store.issue_invitation(), "")
    _, other_token = store.register("other", "a test other password", store.issue_invitation(), "")
    _, owner_token = store.register("owner", "a test owner password", store.issue_invitation(owner=True), "")
    conversations = ConversationStore(store, member["id"])
    history = conversations.create("A private history title")
    request_id = uuid4().hex
    turn = conversations.add_turn(
        history["id"], 0, question="private question",
        response={"answer": "shared answer", "request_id": request_id, "release": "query-version",
                  "rows": [{"private row": "not shared"}], "status": "ok"},
        context={"private context": "not shared"}, resets_context=False,
    )
    app = FastAPI()
    app.include_router(feedback.router)
    app.include_router(admin.router)
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        cookie = lambda token: {"Cookie": f"{auth.ACCOUNT_COOKIE}={token}"}
        body = {"id": uuid4().hex, "category": "misunderstood", "turn_id": turn["id"]}
        assert client.post("/api/feedback", json=body).status_code == 401
        assert client.post("/api/feedback", json=body, headers={**cookie(member_token), "Origin": "https://other.example"}).status_code == 403
        assert client.post("/api/feedback", json=body, headers=cookie(other_token)).status_code == 404
        assert client.get("/api/admin/feedback", headers=cookie(member_token)).status_code == 403

        submitted = client.post("/api/feedback", json=body, headers=cookie(member_token))
        assert submitted.status_code == 201 and submitted.json()["content_shared"] is False
        duplicate = client.post("/api/feedback", json=body, headers=cookie(member_token))
        assert duplicate.json() == submitted.json()
        listing = client.get("/api/admin/feedback?status=pending", headers=cookie(owner_token)).json()
        assert len(listing["items"]) == 1
        row = listing["items"][0]
        assert row["shared_question"] is None and row["shared_answer"] is None
        assert (row["request_id"], row["release"], row["query_release"]) == (request_id, "test-revision", "query-version")

        shared = client.post("/api/feedback", json={**body, "id": uuid4().hex, "include_content": True},
                             headers=cookie(member_token))
        failed = client.post("/api/feedback", json={"id": uuid4().hex, "category": "slow",
                             "incident_id": uuid4().hex, "failed_question": "shared failed question",
                             "include_content": True}, headers=cookie(member_token))
        assert shared.json()["content_shared"] is True and failed.json()["content_shared"] is True
        items = client.get("/api/admin/feedback", headers=cookie(owner_token))
        by_id = {item["id"]: item for item in items.json()["items"]}
        assert by_id[shared.json()["id"]]["shared_question"] == "private question"
        assert by_id[shared.json()["id"]]["shared_answer"] == "shared answer"
        assert by_id[failed.json()["id"]]["shared_question"] == "shared failed question"
        assert by_id[failed.json()["id"]]["scene"] == "request_failure"
        assert "private row" not in items.text and "private context" not in items.text

        general = client.post("/api/feedback", json={
            "id": uuid4().hex, "source": "account", "category": "suggestion", "note": "Account feedback",
            "turn_id": turn["id"], "include_content": True, "incident_id": request_id,
            "failed_question": "this must not be attached",
        }, headers=cookie(member_token))
        assert general.status_code == 201 and general.json()["content_shared"] is False
        general_item = next(item for item in client.get("/api/admin/feedback", headers=cookie(owner_token)).json()["items"]
                            if item["id"] == general.json()["id"])
        assert general_item["scene"] == "account_feedback" and general_item["note"] == "Account feedback"
        assert general_item["request_id"] is None and general_item["shared_question"] is None
        update_path = "/api/admin/feedback/" + row["id"]
        change = {"status": "investigating", "expected_status": "pending", "resolution": "Reproduced"}
        assert client.patch(update_path, json=change, headers=cookie(member_token)).status_code == 403
        assert client.patch(update_path, json=change, headers=cookie(owner_token)).status_code == 200
        assert client.patch(update_path, json={**change, "status": "resolved"}, headers=cookie(owner_token)).status_code == 409
        resolved = {**change, "status": "resolved", "expected_status": "investigating",
                    "expected_resolution": "Reproduced", "resolution": "Verified"}
        assert client.patch(update_path, json=resolved, headers=cookie(owner_token)).status_code == 200
        assert client.get("/api/admin/feedback?status=resolved", headers=cookie(owner_token)).json()["items"][0]["resolution"] == "Verified"
        audit = client.get("/api/admin/audit", headers=cookie(owner_token)).json()["items"]
        assert [event["action"] for event in audit] == ["feedback_update", "feedback_update"]


def test_sales_volume_synonym_matches_catalog_ranking():
    task = resolve_catalog_task("近30天销售量最高的产品")
    assert task["metric_id"] == "units_sold" and task["limit"] == 1
    assert task["dimensions"] == ["商品"]
