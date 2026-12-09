import time

import pyotp
from cryptography.fernet import Fernet
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.accounts import AccountStore
from app.api import admin, auth
from app.core.config import Settings
from app.core.public_demo import PublicDemoGate


def test_admin_enrollment_login_and_recovery(tmp_path, monkeypatch):
    origin = "https://datapeak.example"
    password = "correct horse battery staple"
    key = Fernet.generate_key().decode()
    path = tmp_path / "accounts.sqlite3"
    store = AccountStore(path, key)
    store.initialize()
    settings = Settings(public_demo=True, login_required=True, account_db_path=path, public_demo_origin=origin,
                        admin_mfa_required=True, admin_mfa_key=key)
    monkeypatch.setattr(auth, "get_settings", lambda: settings)
    monkeypatch.setattr(admin, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "_gate", PublicDemoGate(per_session=30, total=100, concurrency=2))
    app = FastAPI()
    app.include_router(auth.router)
    app.include_router(admin.router)
    credentials = {"username": "owner", "password": password}
    with TestClient(app, base_url=origin, headers={"Origin": origin}) as client, TestClient(
        app, base_url=origin, headers={"Origin": origin},
    ) as another:
        owner = client.post("/api/auth/register", json={
            **credentials, "invitation": store.issue_invitation(owner=True),
        }).json()["user"]
        headers = {"X-DataPeak-Account": owner["id"]}
        assert client.get("/api/admin/overview").status_code == 403
        ordinary, _ = store.register("member", password, store.issue_invitation(), "")
        assert store.grant_owner_mfa_grace(ordinary["username"]) is None
        expiry = store.grant_owner_mfa_grace("owner")
        assert client.get("/api/auth/me").json()["user"]["owner_mfa_grace_until"] == expiry
        assert client.get("/api/admin/overview").status_code == 200
        with store.connection() as db:
            db.execute("UPDATE owner_mfa_grace SET expires_at=0 WHERE account_id=?", (owner["id"],))
        assert client.get("/api/admin/overview").status_code == 403
        assert store.grant_owner_mfa_grace("owner")
        assert client.post("/api/auth/mfa/setup", json={"password": password}).status_code == 401
        assert client.post("/api/auth/mfa/setup", json={"password": "wrong password"}, headers=headers).status_code == 400
        setup = client.post("/api/auth/mfa/setup", json={"password": password}, headers=headers)
        assert setup.headers["cache-control"] == "no-store"
        secret = setup.json()["secret"]
        with store.connection() as db:
            assert secret.encode() not in db.execute("SELECT secret FROM account_mfa").fetchone()[0]
        totp = pyotp.TOTP(secret)
        now = int(time.time())
        confirmation = {"code": totp.at(now)}
        valid_codes = {totp.at(now + offset) for offset in (-60, -30, 0, 30, 60)}
        invalid_code = next(code for digit in range(10) if (code := str(digit) * 6) not in valid_codes)
        assert client.post("/api/auth/mfa/confirm", json={"code": invalid_code}, headers=headers).status_code == 400
        assert another.post("/api/auth/login", json=credentials).status_code == 200
        assert another.post("/api/auth/mfa/confirm", json=confirmation, headers=headers).status_code == 400
        confirmed = client.post("/api/auth/mfa/confirm", json=confirmation, headers=headers)
        assert confirmed.json()["user"]["mfa_enabled"]
        assert "owner_mfa_grace_until" not in confirmed.json()["user"]
        with store.connection() as db:
            assert db.execute("SELECT 1 FROM owner_mfa_grace").fetchone() is None
        assert store.grant_owner_mfa_grace("owner") is None
        recovery = confirmed.json()["recovery_codes"]
        assert len(set(recovery)) == 5
        assert client.get("/api/admin/overview").status_code == 200
        assert another.get("/api/admin/overview").status_code == 401
        assert client.post("/api/auth/mfa/setup", json={"password": password}, headers=headers).status_code == 403
        assert client.post("/api/auth/logout").status_code == 200
        pending = client.post("/api/auth/login", json=credentials)
        assert pending.status_code == 401 and pending.json()["detail"]["code"] == "mfa_required"
        assert "set-cookie" not in pending.headers
        assert client.post("/api/auth/login", json={**credentials, "mfa_code": invalid_code}).status_code == 401
        assert client.post("/api/auth/login", json={**credentials, "mfa_code": confirmation["code"]}).status_code == 401
        code = totp.at(now + 30)
        assert client.post("/api/auth/login", json={**credentials, "mfa_code": code}).status_code == 200
        assert another.post("/api/auth/login", json={**credentials, "mfa_code": code}).status_code == 401
        assert another.post("/api/auth/login", json={**credentials, "mfa_code": recovery[0]}).status_code == 200
        assert client.post("/api/auth/login", json={**credentials, "mfa_code": recovery[0]}).status_code == 401
        assert store.reset_mfa("owner")
        assert another.get("/api/admin/overview").status_code == 401
        assert client.post("/api/auth/login", json=credentials).status_code == 200
        assert client.get("/api/admin/overview").status_code == 403
