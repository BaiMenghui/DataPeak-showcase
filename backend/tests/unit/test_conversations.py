from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import AccountStore
from app.api import auth, conversations
from app.conversations import ConversationStore
from app.core.config import Settings
from app.core.public_demo import PublicDemoGate

ORIGIN = "https://datapeak.example"
HEADERS = {"Origin": ORIGIN}


def test_conversation_access_uses_signed_in_owner(tmp_path, monkeypatch):
    path = tmp_path / "accounts.sqlite3"
    accounts = AccountStore(path)
    accounts.initialize()
    alice, alice_token = accounts.register("alice", "a long test password", accounts.issue_invitation(), "")
    _, bob_token = accounts.register("bobby", "a long test password", accounts.issue_invitation(), "")
    monkeypatch.setattr(auth, "get_settings", lambda: Settings(
        account_db_path=path, public_demo=True, public_demo_origin=ORIGIN,
    ))
    gate = PublicDemoGate(per_session=10, total=20, concurrency=2)
    monkeypatch.setattr(conversations, "get_public_demo_gate", lambda: gate)
    received = []

    def analyze(question, request_id, session_id, history):
        received.append(history)
        return {"intent": {}, "answer": question, "sql_draft": "private SQL", "trace": ["private trace"]}

    monkeypatch.setattr(conversations, "run_with_history", analyze)
    monkeypatch.setattr(conversations, "history_record", lambda question, _: {"question": question})
    app = FastAPI()
    app.include_router(conversations.router)
    path_api = "/api/conversations"

    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get(path_api).status_code == 401
        client.cookies.set(auth.ACCOUNT_COOKIE, alice_token)
        created = client.post(path_api, json={"title": " 新分析 ", "account_id": "ignored"}, headers=HEADERS)
        assert created.status_code == 201
        assert created.json()["title"] == "新分析"
        key = created.json()["id"]
        route = f"{path_api}/{key}"
        arg = {"question": "上个月订单量是多少？"}
        assert client.post(route + "/query", json=arg, headers=HEADERS).status_code == 201
        assert client.delete(route).status_code == 403
        assert client.get(path_api).json()["items"][0]["id"] == key
        assert ConversationStore(AccountStore(path), alice["id"]).context(key)[1] == [arg]

        client.cookies.set(auth.ACCOUNT_COOKIE, bob_token)
        stale_headers = {**HEADERS, "X-DataPeak-Account": alice["id"]}
        assert client.get(path_api, headers=stale_headers).status_code == 401
        assert client.post(path_api, json={}, headers=stale_headers).status_code == 401
        assert client.get(path_api).json()["items"] == []
        assert client.get(route).status_code == 404
        assert client.post(route + "/query", json=arg, headers=HEADERS).status_code == 404
        assert client.delete(route, headers=HEADERS).status_code == 404
        assert received == [[]]

        client.cookies.set(auth.ACCOUNT_COOKIE, alice_token)
        turn = client.post(route + "/query", json={"question": "那上周呢？"}, headers=HEADERS)
        assert turn.status_code == 201
        assert received[-1] == [arg]
        assert {"sql", "trace", "context"}.isdisjoint(turn.json()["response"])
        page = client.get(route, params={"limit": 1}).json()
        assert page["messages"][0]["question"] == "那上周呢？"
        earlier = client.get(route, params={"before": page["next_before"]}).json()
        assert earlier["messages"][0]["question"] == arg["question"]
        assert client.delete(route, headers=HEADERS).status_code == 204
        assert client.get(route).status_code == 404
        with accounts.connection() as db:
            assert db.execute("SELECT COUNT(*) FROM conversation_turns").fetchone()[0] == 0


def test_stale_writes_never_revive_deleted_history(tmp_path):
    accounts = AccountStore(tmp_path / "accounts.sqlite3")
    accounts.initialize()
    user, _ = accounts.register("alice", "a long test password", accounts.issue_invitation(), "")
    store = ConversationStore(accounts, user["id"])
    key = store.create("经营分析")["id"]
    version, _ = store.context(key)
    kwargs = {"question": "订单量", "response": {}, "context": {"question": "订单量"}, "resets_context": False}
    assert store.add_turn(key, version, **kwargs)
    assert store.add_turn(key, version, **kwargs) is None
    reset = {**kwargs, "context": None, "resets_context": True}
    assert store.add_turn(key, version + 1, **reset)
    assert store.context(key) == (version + 2, [])
    assert len(store.detail(key, 50, None)["messages"]) == 2
    assert store.delete(key)
    assert store.add_turn(key, version + 2, **kwargs) is None
    assert store.context(key) is None
