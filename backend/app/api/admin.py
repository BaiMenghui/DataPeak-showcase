"""DataPeak administration endpoints for the authenticated web workspace."""
import time
import secrets
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StringConstraints
from typing import Annotated, Literal

from app.accounts import _digest
from app.api.auth import AccountRoute, account_store, signed_in_user
from app.core.config import get_settings

router = APIRouter(prefix="/api/admin", route_class=AccountRoute)


def administrator(user: Annotated[dict | None, Depends(signed_in_user)], request: Request) -> dict:
    if user is None:
        raise HTTPException(401, "请先登录")
    expected = request.headers.get("X-DataPeak-Account")
    if expected is not None and expected != user["id"]:
        raise HTTPException(401, "登录账号已切换")
    if user["role"] not in ("operator", "owner"):
        raise HTTPException(403, "当前账号没有后台权限")
    if get_settings().admin_mfa_required and not user.get("mfa_enabled") and not user.get("owner_mfa_grace_until"):
        raise HTTPException(403, "请在账号页绑定验证器后进入管理后台")
    return user


Admin = Annotated[dict, Depends(administrator)]
FeedbackStatus = Literal["pending", "investigating", "resolved"]


def owner(actor: Admin) -> dict:
    if actor["role"] != "owner":
        raise HTTPException(403, "仅所有者可以访问此功能")
    return actor


Owner = Annotated[dict, Depends(owner)]


@router.get("/runtime-logs")
def runtime_logs(
    actor: Owner,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    username: Annotated[str | None, Query(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_]+$")] = None,
    status: Literal["ok", "clarification", "error", "rejected"] | None = None,
):
    with account_store().connection() as db:
        rows = db.execute("""
            SELECT q.id, a.username, q.kind, q.status, q.duration_ms, q.created_at
            FROM query_events q JOIN accounts a ON a.id=q.account_id
            WHERE (? IS NULL OR a.username=?) AND (? IS NULL OR q.status=?)
            ORDER BY q.created_at DESC, q.id DESC LIMIT 51 OFFSET ?
        """, (username, username.lower() if username else None, status, status, offset)).fetchall()
    return {"items": [dict(row) for row in rows[:50]], "next_offset": offset + 50 if len(rows) > 50 else None}


_USERS = """SELECT a.id,a.username,COALESCE(p.role,'member') AS role,COALESCE(p.enabled,1) AS enabled
            FROM accounts a LEFT JOIN account_permissions p ON p.account_id=a.id"""


def _account(db, key):
    return db.execute(_USERS + " WHERE a.id=?", (key,)).fetchone()


def _audit(db, actor, action, target, detail=""):
    db.execute("INSERT INTO admin_audit (actor,action,target,detail,created_at) VALUES (?,?,?,?,?)",
               (actor["username"], action, target, detail, int(time.time())))


def _active_admin(db, actor):
    db.execute("BEGIN IMMEDIATE")
    current = _account(db, actor["id"])
    if not current or not current["enabled"] or current["role"] not in ("operator", "owner"):
        raise HTTPException(403, "当前账号没有后台权限")
    return current


def _target(db, actor, target_id):
    current = _active_admin(db, actor)
    target = _account(db, target_id)
    if target is None:
        raise HTTPException(404, "账号不存在")
    if current["role"] == "operator" and target["role"] != "member":
        raise HTTPException(403, "运营管理员只能管理普通账号")
    return current, target


class AccountChange(BaseModel):
    role: Literal["owner", "operator", "member"] | None = None
    enabled: bool | None = None


@router.get("/accounts")
def accounts(actor: Admin, offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0):
    with account_store().connection() as db:
        rows = db.execute(_USERS + " ORDER BY a.username LIMIT 51 OFFSET ?", (offset,)).fetchall()
        return {"items": [dict(row) for row in rows[:50]], "next_offset": offset + 50 if len(rows) > 50 else None}


@router.patch("/accounts/{account_id}")
def update_account(account_id: UUID, body: AccountChange, actor: Admin):
    with account_store().connection() as db:
        current, target = _target(db, actor, account_id.hex)
        if body.role is not None and current["role"] != "owner":
            raise HTTPException(403, "只有所有者可以分配角色")
        role = body.role or target["role"]
        enabled = int(body.enabled) if body.enabled is not None else target["enabled"]
        if (role, enabled) != (target["role"], target["enabled"]):
            if target["role"] == "owner" and (role != "owner" or not enabled):
                owners = db.execute("SELECT COUNT(*) FROM account_permissions WHERE role='owner' AND enabled=1").fetchone()[0]
                if owners <= 1:
                    raise HTTPException(409, "须保留至少一个启用的所有者")
            db.execute("""INSERT INTO account_permissions VALUES (?,?,?)
                          ON CONFLICT(account_id) DO UPDATE SET role=excluded.role,enabled=excluded.enabled""",
                       (target["id"], role, enabled))
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (target["id"],))
            if not enabled:
                db.execute("DELETE FROM password_resets WHERE account_id=?", (target["id"],))
            _audit(db, actor, "account_change", target["username"],
                   f"角色 {target['role']} → {role}，启用 {bool(target['enabled'])} → {bool(enabled)}")
        return dict(_account(db, target["id"]))


@router.post("/accounts/{account_id}/password-reset", status_code=201)
def password_reset(account_id: UUID, actor: Admin):
    with account_store().connection() as db:
        _, target = _target(db, actor, account_id.hex)
        if not target["enabled"]:
            raise HTTPException(409, "请先恢复账号")
        token = secrets.token_urlsafe(32)
        expires = int(time.time()) + 30 * 60
        db.execute("DELETE FROM password_resets WHERE account_id=?", (target["id"],))
        db.execute("INSERT INTO password_resets VALUES (?,?,?)", (_digest(token), target["id"], expires))
        _audit(db, actor, "password_reset_issue", target["username"])
        return {"code": token, "expires_at": expires}


@router.get("/invitations")
def invitations(actor: Admin, offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0):
    with account_store().connection() as db:
        rows = db.execute("""SELECT id,role,created_at,expires_at,used_at,revoked_at
                   FROM managed_invitations WHERE role='member' OR ?='owner'
                   ORDER BY created_at DESC,id DESC LIMIT 51 OFFSET ?""", (actor["role"], offset)).fetchall()
        return {"items": [dict(row) for row in rows[:50]], "next_offset": offset + 50 if len(rows) > 50 else None}


@router.post("/invitations", status_code=201)
def invite(actor: Admin):
    store = account_store()
    with store.connection() as db:
        _active_admin(db, actor)
        key, token = store.new_invitation(db)
        _audit(db, actor, "invite_issue", key)
        expires = db.execute("SELECT expires_at FROM managed_invitations WHERE id=?", (key,)).fetchone()[0]
    return {"id": key, "code": token, "expires_at": expires}


@router.delete("/invitations/{invitation_id}")
def revoke(invitation_id: UUID, actor: Admin):
    with account_store().connection() as db:
        current = _active_admin(db, actor)
        now = int(time.time())
        row = db.execute("""UPDATE managed_invitations SET revoked_at=? WHERE id=?
                           AND (role='member' OR ?='owner') AND expires_at>?
                           AND used_at IS NULL AND revoked_at IS NULL RETURNING digest""",
                         (now, invitation_id.hex, current["role"], now)).fetchone()
        if row is None:
            raise HTTPException(404, "可撤销的邀请码不存在")
        db.execute("DELETE FROM invitations WHERE digest=?", (row["digest"],))
        _audit(db, actor, "invite_revoke", invitation_id.hex)
        return {"revoked": True}


@router.get("/audit")
def audit(actor: Admin, offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0):
    if actor["role"] != "owner":
        raise HTTPException(403, "只有所有者可以查看操作日志")
    with account_store().connection() as db:
        rows = db.execute("SELECT * FROM admin_audit ORDER BY id DESC LIMIT 51 OFFSET ?", (offset,)).fetchall()
        return {"items": [dict(row) for row in rows[:50]], "next_offset": offset + 50 if len(rows) > 50 else None}


@router.get("/feedback")
def feedback(actor: Admin, offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
             status: FeedbackStatus | None = None):
    with account_store().connection() as db:
        rows = db.execute(
            """SELECT id,category,scene,outcome,request_id,query_release,release,note,shared_question,
                      shared_answer,status,resolution,created_at,updated_at FROM user_feedback
               WHERE (? IS NULL OR status=?) ORDER BY created_at DESC,id DESC LIMIT 21 OFFSET ?""",
            (status, status, offset),
        ).fetchall()
    return {"items": [dict(row) for row in rows[:20]], "next_offset": offset + 20 if len(rows) > 20 else None}


class FeedbackUpdate(BaseModel):
    status: FeedbackStatus
    resolution: str = Field(default="", max_length=1000)
    expected_status: FeedbackStatus
    expected_resolution: str | None = Field(default=None, max_length=1000)


@router.patch("/feedback/{feedback_id}")
def update_feedback(feedback_id: UUID, body: FeedbackUpdate, actor: Admin):
    with account_store().connection() as db:
        _active_admin(db, actor)
        previous = db.execute("SELECT status,resolution FROM user_feedback WHERE id=?", (feedback_id.hex,)).fetchone()
        if previous is None:
            raise HTTPException(404, "反馈不存在")
        current = (previous["status"], previous["resolution"])
        desired = (body.status, body.resolution.strip() or None)
        if current != desired:
            if current != (body.expected_status, body.expected_resolution):
                raise HTTPException(409, "反馈已被其他管理员更新，请重读后再处理。")
            db.execute("UPDATE user_feedback SET status=?,resolution=?,updated_at=? WHERE id=?",
                       (*desired, int(time.time()), feedback_id.hex))
            _audit(db, actor, "feedback_update", feedback_id.hex, f"{current[0]} → {desired[0]}")
    return {"id": feedback_id.hex, "status": body.status}


class TestLogFields(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]


class TestLogCreate(TestLogFields):
    id: UUID


class TestLogUpdate(TestLogFields):
    revision: int = Field(ge=1, le=2**63 - 1)


_TEST_LOG_COLUMNS = "id,title,content,revision,created_at,updated_at"


def _test_log(db, key, author_id):
    return db.execute(
        f"SELECT {_TEST_LOG_COLUMNS} FROM owner_test_logs WHERE id=? AND author_id=?", (key, author_id),
    ).fetchone()


def _require_active_owner(db, actor):
    if _active_admin(db, actor)["role"] != "owner":
        raise HTTPException(403, "仅所有者可以访问测试日志")


@router.get("/test-logs")
def test_logs(actor: Owner, offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0):
    with account_store().connection() as db:
        rows = db.execute(
            f"""SELECT {_TEST_LOG_COLUMNS} FROM owner_test_logs WHERE author_id=?
                ORDER BY created_at DESC,id DESC LIMIT 21 OFFSET ?""",
            (actor["id"], offset),
        ).fetchall()
    return {"items": [dict(row) for row in rows[:20]], "next_offset": offset + 20 if len(rows) > 20 else None}


@router.post("/test-logs", status_code=201)
def create_test_log(body: TestLogCreate, actor: Owner):
    with account_store().connection() as db:
        _require_active_owner(db, actor)
        now = int(time.time())
        db.execute(
            """INSERT INTO owner_test_logs (id,author_id,title,content,created_at,updated_at)
               VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO NOTHING""",
            (body.id.hex, actor["id"], body.title, body.content, now, now),
        )
        row = _test_log(db, body.id.hex, actor["id"])
        if row is None:
            raise HTTPException(409, "日志编号冲突，请重新打开表单。")
        return dict(row)


@router.patch("/test-logs/{log_id}")
def update_test_log(log_id: UUID, body: TestLogUpdate, actor: Owner):
    with account_store().connection() as db:
        _require_active_owner(db, actor)
        row = _test_log(db, log_id.hex, actor["id"])
        if row is None:
            raise HTTPException(404, "测试日志不存在")
        if (row["title"], row["content"]) != (body.title, body.content):
            if row["revision"] != body.revision:
                raise HTTPException(409, "这条日志已更新，请重新读取后再编辑。")
            db.execute(
                """UPDATE owner_test_logs SET title=?,content=?,revision=revision+1,updated_at=?
                   WHERE id=? AND author_id=?""",
                (body.title, body.content, int(time.time()), log_id.hex, actor["id"]),
            )
        return dict(_test_log(db, log_id.hex, actor["id"]))


@router.get("/overview")
def overview(actor: Admin, days: Annotated[int, Query(ge=1, le=90)] = 30):
    since = int(time.time()) - days * 86400
    with account_store().connection() as db:
        daily = db.execute(
            """SELECT date(created_at,'unixepoch','+8 hours') AS date,COUNT(*) AS queries,
                      COUNT(DISTINCT account_id) AS active_accounts,SUM(status='ok') AS succeeded,
                      ROUND(AVG(duration_ms)) AS avg_ms
               FROM query_events WHERE created_at>=? GROUP BY date ORDER BY date""", (since,)
        ).fetchall()
        categories = db.execute("""SELECT kind,status,COUNT(*) AS count FROM query_events
                   WHERE created_at>=? GROUP BY kind,status ORDER BY kind,status""", (since,)
        ).fetchall()
    return {"days": days, "daily": [dict(row) for row in daily], "categories": [dict(row) for row in categories]}
