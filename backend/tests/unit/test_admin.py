import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import AccountStore
from app.api import admin, auth
from app.api.routes import router as query_router
from app.core.config import Settings
from app.core.public_demo import PublicDemoGate
from app.query_events import record_query

ORIGIN = "https://datapeak.example"
PASSWORD = "correct horse battery staple"


def test_login_gate_and_administration(tmp_path, monkeypatch):
    path = tmp_path / "accounts.sqlite3"
    store = AccountStore(path)
    store.initialize()
    config = Settings(public_demo=True, login_required=True, account_db_path=path,
                      public_demo_origin=ORIGIN, public_demo_signing_key="A" * 48)
    monkeypatch.setattr(auth, "get_settings", lambda: config)
    monkeypatch.setattr("app.api.routes.settings", config)
    monkeypatch.setattr("app.query_events.get_settings", lambda: config)
    monkeypatch.setattr(auth, "_gate", PublicDemoGate(per_session=20, total=100, concurrency=2))
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(query_router)

    def client():
        return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})

    def register(browser, username, code, status=201):
        result = browser.post("/api/auth/register", json={
            "username": username, "password": PASSWORD, "invitation": code, "role": "owner",
        })
        assert result.status_code == status, result.text
        return result.json().get("user")

    with client() as guest, client() as owner, client() as operator, client() as member:
        assert guest.get("/api/admin/overview").status_code == 401
        logs = "/api/admin/runtime-logs"
        assert guest.get(logs).status_code == 401
        assert guest.post("/query", json={"question": "昨天的经营日报"}).status_code == 401
        bootstrap = store.issue_invitation(owner=True)
        with pytest.raises(ValueError):
            store.issue_invitation(owner=True)
        owner_identity = register(owner, "owner_user", bootstrap)
        assert owner_identity["role"] == "owner"
        register(guest, "second_owner", bootstrap, status=400)
        with pytest.raises(ValueError):
            store.issue_invitation(owner=True)
        owner_path = "/api/admin/accounts/" + owner_identity["id"]
        assert owner.patch(owner_path, json={"enabled": False}).status_code == 409

        operator_identity = register(operator, "ordinary_admin", store.issue_invitation())
        assert operator_identity["role"] == "member"
        assert operator.get("/api/admin/accounts").status_code == 403
        operator_path = "/api/admin/accounts/" + operator_identity["id"]
        assert owner.patch(operator_path, json={"role": "operator"}).status_code == 200
        assert operator.get("/api/auth/me").json()["user"] is None
        assert operator.post("/api/auth/login", json={"username": "ordinary_admin", "password": PASSWORD}).status_code == 200
        assert operator.patch(owner_path, json={"enabled": False}).status_code == 403
        assert operator.get("/api/admin/audit").status_code == 403

        invite = operator.post("/api/admin/invitations").json()
        assert operator.delete("/api/admin/invitations/" + invite["id"]).status_code == 200
        register(member, "regular_user", invite["code"], status=400)
        member_identity = register(member, "regular_user", operator.post("/api/admin/invitations").json()["code"])
        member_path = "/api/admin/accounts/" + member_identity["id"]
        assert operator.patch(member_path, json={"role": "owner"}).status_code == 403
        assert operator.patch(member_path, json={"enabled": False}).status_code == 200
        assert member.get("/api/auth/me").json()["user"] is None
        assert operator.patch(member_path, json={"enabled": True}).status_code == 200
        code = operator.post(member_path + "/password-reset").json()["code"]
        data = {"code": code, "password": "a different long password"}
        assert member.post("/api/auth/reset-password", json=data).status_code == 200
        assert member.post("/api/auth/reset-password", json=data).status_code == 400
        assert member.post("/api/auth/login", json={"username": "regular_user", "password": PASSWORD}).status_code == 401
        assert member.post("/api/auth/login", json={"username": "regular_user", "password": data["password"]}).status_code == 200

        record_query(member_identity["id"], {"intent": {"analysis_kind": "daily_report"},
                     "total_duration_ms": 12, "question": "sensitive example"}, "ok")
        overview = operator.get("/api/admin/overview").json()
        assert overview["categories"] == [{"kind": "daily", "status": "ok", "count": 1}]
        assert overview["daily"][0]["active_accounts"] == 1
        assert member.get(logs).status_code == 403
        assert operator.get(logs).status_code == 403
        item, = owner.get(logs, params={"username": "REGULAR_USER", "status": "ok"}).json()["items"]
        assert set(item) == {"id", "username", "kind", "status", "duration_ms", "created_at"}
        assert item["username"] == "regular_user" and item["duration_ms"] == 12
        assert owner.get(logs, params={"status": "error"}).json()["items"] == []
        with store.connection() as db:
            db.executemany("""
                INSERT INTO query_events (account_id,kind,status,duration_ms,created_at)
                VALUES (?,'query','clarification',15,?)
            """, [(operator_identity["id"], item["created_at"])] * 50)
        first_page = owner.get(logs).json()
        assert first_page["next_offset"] == 50 and len(first_page["items"]) == 50
        assert all(row["username"] == "ordinary_admin" for row in first_page["items"])
        assert owner.get(logs, params={"offset": 50}).json() == {"items": [item], "next_offset": None}
        audit = owner.get("/api/admin/audit").json()["items"]
        assert {row["action"] for row in audit} >= {"invite_issue", "account_change", "password_reset_issue"}
        assert b"sensitive example" not in path.read_bytes()
