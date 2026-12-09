from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import SESSION_TTL, AccountStore
from app.api import auth
from app.core.public_demo import COOKIE, PILOT_COOKIE, PublicDemoGate

ORIGIN = "https://datapeak.example"
PASSWORD = "correct horse battery staple"


def test_invitation_and_account_sessions_are_atomic_and_durable(tmp_path, monkeypatch):
    path = tmp_path / "accounts.sqlite3"
    store = AccountStore(path)
    store.initialize()
    clock = SimpleNamespace(time=lambda: 1_000_000)
    monkeypatch.setattr("app.accounts.time", clock)
    invitation = store.issue_invitation()

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(lambda name: store.register(name, PASSWORD, invitation, ""), ("alice", "bobby")))
    responses = [value for value in attempts if value is not None]
    assert len(responses) == 1
    user, token = responses[0]

    restarted = AccountStore(path)
    restarted.initialize()
    assert restarted.current_user(token) == user
    assert restarted.login(user["username"], "wrong password", "") is None
    replacement = restarted.login(user["username"], PASSWORD, token)
    assert replacement is not None
    assert restarted.current_user(token) is None
    assert restarted.current_user(replacement[1]) == user

    invite = restarted.issue_invitation()
    assert restarted.register(user["username"], PASSWORD, invite, "") is None
    assert restarted.register("charlie", PASSWORD, invite, "") is not None
    clock.time = lambda: 1_000_000 + SESSION_TTL
    assert restarted.current_user(replacement[1]) is None
    assert PASSWORD.encode() not in path.read_bytes()
    assert token.encode() not in path.read_bytes()
    assert invitation.encode() not in path.read_bytes()


def test_login_browser_cookie_and_guard(tmp_path, monkeypatch):
    path = tmp_path / "accounts.sqlite3"
    store = AccountStore(path)
    store.initialize()
    settings = SimpleNamespace(account_db_path=path, public_demo=True, public_demo_origin=ORIGIN, admin_mfa_key="")
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "_gate", PublicDemoGate(per_session=5, total=30, concurrency=2))
    app = FastAPI()
    app.include_router(auth.router)
    headers = {"Origin": ORIGIN}
    with TestClient(app, base_url=ORIGIN) as alice, TestClient(app, base_url=ORIGIN) as bob:
        assert alice.get("/api/auth/me").json() == {"user": None}
        assert alice.post("/api/auth/logout").status_code == 403
        alice.cookies.set(COOKIE, "public-cookie", domain="datapeak.example")
        alice.cookies.set(PILOT_COOKIE, "pilot-cookie", domain="datapeak.example")
        payload = {"username": "Alice", "password": PASSWORD, "invitation": store.issue_invitation()}
        first = alice.post("/api/auth/register", json=payload, headers=headers)
        assert first.status_code == 201
        assert first.headers["Cache-Control"] == "no-store"
        assert all(flag in first.headers["Set-Cookie"] for flag in ("Secure", "HttpOnly", "SameSite=lax"))
        assert PILOT_COOKIE not in alice.cookies
        assert alice.cookies.get(COOKIE) == "public-cookie"
        alice_user = first.json()["user"]
        assert alice_user["username"] == "alice"
        alice_token = alice.cookies.get(auth.ACCOUNT_COOKIE)
        assert alice.get("/api/auth/me").json() == {"user": alice_user}

        assert bob.get("/api/auth/me").json() == {"user": None}
        second = {**payload, "username": "Bobby"}
        assert bob.post("/api/auth/register", json=second, headers=headers).status_code == 400
        second["invitation"] = store.issue_invitation()
        bob_user = bob.post("/api/auth/register", json=second, headers=headers).json()["user"]
        assert bob_user["id"] != alice_user["id"]
        assert bob.get("/api/auth/me").json() == {"user": bob_user}

        assert alice.post("/api/auth/logout", headers=headers).status_code == 200
        assert alice.get("/api/auth/me", headers={"Cookie": f"{auth.ACCOUNT_COOKIE}={alice_token}"}).json() == {"user": None}
        assert alice.post("/api/auth/login", json={"username": "Alice", "password": PASSWORD}, headers=headers).json()["user"] == alice_user
        short_password = "sensitive"
        invalid = alice.post("/api/auth/login", json={"username": "Alice", "password": short_password}, headers=headers)
        assert invalid.status_code == 422
        assert short_password not in invalid.text

        settings.account_db_path = None
        assert alice.get("/api/auth/me").status_code == 404
