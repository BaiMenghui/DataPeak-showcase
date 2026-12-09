from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import AccountStore
from app.api import admin, auth
from app.core.config import Settings

ORIGIN = "https://datapeak.example"
PATH = "/api/admin/test-logs"


def test_owner_test_log_persists_with_individual_access_and_revision_control(tmp_path, monkeypatch):
    config = Settings(account_db_path=tmp_path / "accounts.sqlite3", public_demo=True, public_demo_origin=ORIGIN)
    store = AccountStore(config.account_db_path)
    store.initialize()
    monkeypatch.setattr(auth, "get_settings", lambda: config)
    identities = {}
    for name, role in (("first_owner", "owner"), ("second_owner", "owner"), ("operator", "operator"), ("member", "member")):
        account, token = store.register(name, "test password value", store.issue_invitation(), "")
        if role != "member":
            with store.connection() as db:
                db.execute("INSERT INTO account_permissions VALUES (?,?,1)", (account["id"], role))
        identities[name] = {"Cookie": f"{auth.ACCOUNT_COOKIE}={token}", "X-DataPeak-Account": account["id"]}

    app = FastAPI()
    app.include_router(admin.router)
    body = {"id": uuid4().hex, "title": "平台反馈", "content": "第一行\n第二行"}
    first = identities["first_owner"]
    second = identities["second_owner"]
    with TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}) as client:
        assert client.get(PATH).status_code == 401
        for role in ("operator", "member"):
            assert client.get(PATH, headers=identities[role]).status_code == 403
            assert client.post(PATH, headers=identities[role], json=body).status_code == 403
        assert client.get(PATH, headers={**first, "X-DataPeak-Account": second["X-DataPeak-Account"]}).status_code == 401
        assert client.post(PATH, headers={**first, "Origin": "https://other.example"}, json=body).status_code == 403
        assert client.post(PATH, headers=first, json={**body, "content": "   "}).status_code == 422
        created = client.post(PATH, headers=first, json=body)
        assert created.status_code == 201 and created.json()["revision"] == 1
        assert client.post(PATH, headers=first, json=body).json() == created.json()
        assert client.get(PATH, headers=second).json()["items"] == []
        resource = PATH + "/" + body["id"]
        edit = {"title": "复测", "content": "问题仍可复现", "revision": 1}
        assert client.patch(resource, headers=second, json=edit).status_code == 404
        updated = client.patch(resource, headers=first, json=edit)
        assert updated.status_code == 200 and updated.json()["revision"] == 2
        assert client.patch(resource, headers=first, json={**edit, "content": "旧编辑器"}).status_code == 409

    reopened = AccountStore(config.account_db_path)
    reopened.initialize()
    with reopened.connection() as db:
        saved = db.execute("SELECT content, revision FROM owner_test_logs WHERE id=?", (body["id"],)).fetchone()
        assert (saved["content"], saved["revision"]) == ("问题仍可复现", 2)
