"""Durable storage for invited accounts and revocable browser sessions."""
import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from app.account_mfa import MFA_SCHEMA, AdminMfa, MfaRequired

SESSION_TTL = 8 * 60 * 60
INVITE_TTL = 24 * 60 * 60
OWNER_MFA_GRACE_TTL = 24 * 60 * 60
_DUMMY_SALT = bytes(16)
_DUMMY_HASH = bytes(32)
ROLES = ("member", "operator", "owner")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS invitations (
    digest BLOB PRIMARY KEY,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS account_sessions (
    digest BLOB PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS conversations_account_order
    ON conversations(account_id, updated_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS conversation_turns (
    id INTEGER PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    response TEXT NOT NULL,
    context TEXT,
    resets_context INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS conversation_turns_order ON conversation_turns(conversation_id, id DESC);
CREATE TABLE IF NOT EXISTS account_permissions (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('member','operator','owner')),
    enabled INTEGER NOT NULL CHECK (enabled IN (0,1))
);
CREATE TABLE IF NOT EXISTS managed_invitations (
    id TEXT PRIMARY KEY,
    digest BLOB NOT NULL UNIQUE,
    role TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    used_at INTEGER,
    revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS password_resets (
    digest BLOB PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admin_audit (
    id INTEGER PRIMARY KEY,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL,
    detail TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS query_events (
    id INTEGER PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    duration_ms INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS query_events_day ON query_events(created_at);
CREATE TABLE IF NOT EXISTS user_feedback (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    scene TEXT NOT NULL,
    outcome TEXT,
    request_id TEXT,
    query_release TEXT,
    release TEXT NOT NULL,
    note TEXT,
    shared_question TEXT,
    shared_answer TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    resolution TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS user_feedback_created ON user_feedback(created_at DESC, id DESC);
CREATE TABLE IF NOT EXISTS owner_test_logs (
    id TEXT PRIMARY KEY,
    author_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE RESTRICT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS owner_test_logs_author ON owner_test_logs(author_id, created_at DESC, id DESC);
"""


def _password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=3,
                          maxmem=64 * 1024 * 1024, dklen=32)


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


class AccountStore:
    def __init__(self, path: Path, mfa_key: str = ""):
        self.path = path
        self.mfa = AdminMfa(mfa_key)

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def initialize(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with self.connection() as db:
            db.executescript(_SCHEMA + MFA_SCHEMA)
            db.execute(
                """INSERT OR IGNORE INTO managed_invitations (id, digest, role, created_at, expires_at)
                   SELECT lower(hex(randomblob(16))), digest, 'member', expires_at - ?, expires_at
                   FROM invitations""",
                (INVITE_TTL,),
            )

    def issue_invitation(self, *, owner: bool = False) -> str:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            if owner and (
                db.execute("SELECT 1 FROM account_permissions WHERE role='owner'").fetchone()
                or db.execute("""SELECT 1 FROM managed_invitations
                    WHERE role='owner' AND used_at IS NULL AND revoked_at IS NULL AND expires_at>?""", (now,)).fetchone()
            ):
                raise ValueError("已有所有者或尚未使用的所有者邀请码")
            _, token = self.new_invitation(db, role="owner" if owner else "member")
        return token

    @staticmethod
    def new_invitation(db, role: str = "member") -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        key = uuid4().hex
        digest = _digest(token)
        db.execute("DELETE FROM invitations WHERE expires_at <= ?", (now,))
        db.execute("INSERT INTO invitations VALUES (?, ?)", (digest, now + INVITE_TTL))
        db.execute("""INSERT INTO managed_invitations (id,digest,role,created_at,expires_at)
                      VALUES (?,?,?,?,?)""", (key, digest, role, now, now + INVITE_TTL))
        return key, token

    def register(self, username: str, password: str, invitation: str, previous: str):
        salt = secrets.token_bytes(16)
        password_hash = _password_hash(password, salt)
        user = {"id": uuid4().hex, "username": username}
        try:
            with self.connection() as db:
                now = int(time.time())
                digest = _digest(invitation)
                consumed = db.execute(
                    "DELETE FROM invitations WHERE digest = ? AND expires_at > ?",
                    (digest, now),
                )
                if not consumed.rowcount:
                    return None
                db.execute("INSERT INTO accounts VALUES (?, ?, ?, ?)",
                           (user["id"], username, salt, password_hash))
                invite = db.execute("SELECT role FROM managed_invitations WHERE digest=?", (digest,)).fetchone()
                role = invite["role"] if invite else "member"
                if role == "owner":
                    if db.execute("SELECT 1 FROM account_permissions WHERE role='owner'").fetchone():
                        raise sqlite3.IntegrityError("Owner already assigned")
                    db.execute("INSERT INTO account_permissions VALUES (?, 'owner', 1)", (user["id"],))
                db.execute("UPDATE managed_invitations SET used_at=? WHERE digest=?", (now, digest))
                user["role"] = role
                token = self._start_session(db, user["id"], previous)
        except sqlite3.IntegrityError:
            return None
        return user, token

    def login(self, username: str, password: str, previous: str, mfa_code: str = ""):
        with self.connection() as db:
            row = db.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
            salt, expected = (row["salt"], row["password_hash"]) if row else (_DUMMY_SALT, _DUMMY_HASH)
            matches = hmac.compare_digest(_password_hash(password, salt), expected)
            if not matches or row is None:
                return None
            db.execute("BEGIN IMMEDIATE")
            active = db.execute(
                """SELECT COALESCE(p.role,'member') AS role FROM accounts a
                   LEFT JOIN account_permissions p ON p.account_id=a.id
                   WHERE a.id=? AND a.password_hash=? AND COALESCE(p.enabled,1)=1""",
                (row["id"], expected),
            ).fetchone()
            if active is None:
                return None
            enrolled = self.mfa.enrolled(db, row["id"])
            if enrolled:
                if not mfa_code:
                    raise MfaRequired
                if not self.mfa.verify_login(db, row["id"], mfa_code):
                    return None
            token = self._start_session(db, row["id"], previous)
            user = {"id": row["id"], "username": row["username"], "role": active["role"]}
            self._add_mfa_status(db, user, enrolled)
        return user, token

    @staticmethod
    def _add_mfa_status(db, user: dict, enrolled: bool) -> None:
        if enrolled:
            user["mfa_enabled"] = True
        elif user["role"] == "owner":
            grace = db.execute(
                "SELECT expires_at FROM owner_mfa_grace WHERE account_id=? AND expires_at>?",
                (user["id"], int(time.time())),
            ).fetchone()
            if grace is not None:
                user["owner_mfa_grace_until"] = grace["expires_at"]

    def grant_owner_mfa_grace(self, username: str) -> int | None:
        """Provide one temporary admin grant for an active, unbound owner."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            owner = db.execute("""
                SELECT a.id FROM accounts a JOIN account_permissions p ON p.account_id=a.id
                WHERE a.username=? AND p.role='owner' AND p.enabled=1
                  AND NOT EXISTS (SELECT 1 FROM account_mfa WHERE account_id=a.id AND last_step IS NOT NULL)
            """, (username,)).fetchone()
            if owner is None:
                return None
            expires = int(time.time()) + OWNER_MFA_GRACE_TTL
            db.execute("""
                INSERT INTO owner_mfa_grace VALUES (?,?)
                ON CONFLICT(account_id) DO UPDATE SET expires_at=excluded.expires_at
            """, (owner["id"], expires))
            db.execute("""
                INSERT INTO admin_audit (actor,action,target,detail,created_at)
                VALUES ('server-console','owner_mfa_grace',?,?,?)
            """, (username, str(expires), int(time.time())))
            return expires

    def start_mfa(self, user: dict, token: str, password: str) -> str | None:
        with self.connection() as db:
            row = db.execute("SELECT salt,password_hash FROM accounts WHERE id=?", (user["id"],)).fetchone()
            if row is None or not hmac.compare_digest(_password_hash(password, row["salt"]), row["password_hash"]):
                return None
            db.execute("BEGIN IMMEDIATE")
            if not self._can_enroll(db, user["id"], token, row["password_hash"]):
                return None
            return self.mfa.start(db, user["id"], _digest(token))

    def finish_mfa(self, user: dict, token: str, code: str):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self._can_enroll(db, user["id"], token):
                return None
            codes = self.mfa.finish(db, user["id"], _digest(token), code)
            if codes is None:
                return None
            db.execute("DELETE FROM owner_mfa_grace WHERE account_id=?", (user["id"],))
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (user["id"],))
            session = self._start_session(db, user["id"], token)
        current = {key: value for key, value in user.items() if key != "owner_mfa_grace_until"}
        return {**current, "mfa_enabled": True}, session, codes

    @staticmethod
    def _can_enroll(db, account_id: str, token: str, password_hash: bytes | None = None) -> bool:
        row = db.execute("""
            SELECT a.password_hash FROM accounts a
            JOIN account_permissions p ON p.account_id=a.id
            JOIN account_sessions s ON s.account_id=a.id
            WHERE a.id=? AND s.digest=? AND s.expires_at>? AND p.enabled=1
              AND p.role IN ('operator','owner')
              AND NOT EXISTS (SELECT 1 FROM account_mfa WHERE account_id=a.id AND last_step IS NOT NULL)
        """, (account_id, _digest(token), int(time.time()))).fetchone()
        return row is not None and (password_hash is None or hmac.compare_digest(row["password_hash"], password_hash))

    def reset_mfa(self, username: str) -> bool:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id FROM accounts WHERE username=?", (username,)).fetchone()
            if row is None:
                return False
            account_id = row["id"]
            db.execute("DELETE FROM account_mfa WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM owner_mfa_grace WHERE account_id=?", (account_id,))
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (account_id,))
        return True

    @staticmethod
    def _start_session(db, account_id: str, previous: str) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM account_sessions WHERE expires_at <= ? OR digest = ?",
                   (now, _digest(previous)))
        db.execute("INSERT INTO account_sessions VALUES (?, ?, ?)",
                   (_digest(token), account_id, now + SESSION_TTL))
        return token

    def current_user(self, token: str) -> dict[str, str] | None:
        with self.connection() as db:
            row = db.execute(
                """SELECT accounts.id, accounts.username, COALESCE(p.role,'member') AS role FROM account_sessions
                   JOIN accounts ON accounts.id = account_sessions.account_id
                   LEFT JOIN account_permissions p ON p.account_id=accounts.id
                   WHERE account_sessions.digest = ? AND account_sessions.expires_at > ?
                     AND COALESCE(p.enabled,1)=1""",
                (_digest(token), int(time.time())),
            ).fetchone()
            if row is None:
                return None
            user = dict(row)
            self._add_mfa_status(db, user, self.mfa.enrolled(db, user["id"]))
            return user

    def logout(self, token: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM account_sessions WHERE digest = ?", (_digest(token),))

    def reset_password(self, token: str, password: str) -> bool:
        salt = secrets.token_bytes(16)
        hashed = _password_hash(password, salt)
        with self.connection() as db:
            row = db.execute(
                "DELETE FROM password_resets WHERE digest=? AND expires_at>? RETURNING account_id",
                (_digest(token), int(time.time())),
            ).fetchone()
            if row is None:
                return False
            db.execute("UPDATE accounts SET salt=?,password_hash=? WHERE id=?", (salt, hashed, row["account_id"]))
            db.execute("DELETE FROM account_mfa WHERE account_id=? AND last_step IS NULL", (row["account_id"],))
            db.execute("DELETE FROM account_sessions WHERE account_id=?", (row["account_id"],))
        return True


if __name__ == "__main__":
    import argparse
    from app.core.config import get_settings

    parser = argparse.ArgumentParser(description="Manage DataPeak invitation codes")
    parser.add_argument("command", choices=["invite", "invite-owner", "reset-mfa", "grant-owner-mfa-grace"])
    parser.add_argument("--username")
    args = parser.parse_args()
    settings = get_settings()
    if not settings.public_demo or not settings.account_db_path or settings.validate_environment():
        parser.error("Configure a valid accounts-enabled public demo first")
    store = AccountStore(settings.account_db_path)
    store.initialize()
    if args.command == "grant-owner-mfa-grace":
        if not settings.admin_mfa_required or not args.username:
            parser.error("MFA must be enabled and --username is required")
        expires = store.grant_owner_mfa_grace(args.username.lower())
        if expires is None:
            parser.error("An active owner who has not enrolled in MFA is required")
        print(f"Temporary owner authorization expires at epoch {expires}")
        raise SystemExit(0)
    if args.command == "reset-mfa":
        if not args.username or not store.reset_mfa(args.username.lower()):
            parser.error("An existing --username is required")
        print("MFA reset and sessions revoked")
        raise SystemExit(0)
    try:
        print(store.issue_invitation(owner=args.command == "invite-owner"))
    except ValueError as exc:
        parser.error(str(exc))
