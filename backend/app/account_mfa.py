"""Encrypted TOTP enrollment and single-use recovery for managed accounts."""
import hashlib
import re
import secrets
import time

import pyotp
from cryptography.fernet import Fernet, InvalidToken
from pyotp.exceptions import OTPVerificationError

MFA_SCHEMA = """
CREATE TABLE IF NOT EXISTS account_mfa (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    secret BLOB NOT NULL,
    setup_session BLOB,
    setup_expires INTEGER,
    last_step INTEGER
);
CREATE TABLE IF NOT EXISTS account_mfa_recovery (
    account_id TEXT NOT NULL REFERENCES account_mfa(account_id) ON DELETE CASCADE,
    digest BLOB NOT NULL,
    PRIMARY KEY (account_id, digest)
);
CREATE TABLE IF NOT EXISTS owner_mfa_grace (
    account_id TEXT PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
"""
SETUP_TTL = 600
OTP_PATTERN = re.compile(r"[0-9]{6}")
RECOVERY_PATTERN = re.compile(r"[A-Za-z0-9_-]{22}")


class MfaRequired(Exception):
    pass


class AdminMfa:
    def __init__(self, key: str):
        self.cipher = Fernet(key.encode("ascii")) if key else None

    @staticmethod
    def enrolled(db, account_id: str) -> bool:
        return db.execute(
            "SELECT 1 FROM account_mfa WHERE account_id=? AND last_step IS NOT NULL", (account_id,),
        ).fetchone() is not None

    def start(self, db, account_id: str, session: bytes) -> str | None:
        if self.cipher is None:
            return None
        secret = pyotp.random_base32()
        encrypted = self.cipher.encrypt(secret.encode("ascii"))
        db.execute("""
            INSERT INTO account_mfa (account_id,secret,setup_session,setup_expires) VALUES (?,?,?,?)
            ON CONFLICT(account_id) DO UPDATE SET secret=excluded.secret,
                setup_session=excluded.setup_session, setup_expires=excluded.setup_expires
            WHERE account_mfa.last_step IS NULL
        """, (account_id, encrypted, session, int(time.time()) + SETUP_TTL))
        return secret

    def _time_step(self, encrypted: bytes, code: str) -> int | None:
        if self.cipher is None or not OTP_PATTERN.fullmatch(code):
            return None
        try:
            secret = self.cipher.decrypt(encrypted).decode("ascii")
            return pyotp.TOTP(secret).verify_and_get_timecode(code, valid_window=1)
        except (InvalidToken, OTPVerificationError):
            return None

    def finish(self, db, account_id: str, session: bytes, code: str) -> list[str] | None:
        setup = db.execute("""
            SELECT secret FROM account_mfa
            WHERE account_id=? AND setup_session=? AND setup_expires>? AND last_step IS NULL
        """, (account_id, session, int(time.time()))).fetchone()
        if setup is None:
            return None
        step = self._time_step(setup["secret"], code)
        if step is None:
            return None
        db.execute("""
            UPDATE account_mfa SET setup_session=NULL,setup_expires=NULL,last_step=? WHERE account_id=?
        """, (step, account_id))
        codes = [secrets.token_urlsafe(16) for _ in range(5)]
        db.executemany("INSERT INTO account_mfa_recovery VALUES (?,?)",
                       [(account_id, hashlib.sha256(code.encode("ascii")).digest()) for code in codes])
        return codes

    def verify_login(self, db, account_id: str, code: str) -> bool:
        if self.cipher is None:
            return False
        if RECOVERY_PATTERN.fullmatch(code):
            return bool(db.execute(
                "DELETE FROM account_mfa_recovery WHERE account_id=? AND digest=?",
                (account_id, hashlib.sha256(code.encode("ascii")).digest()),
            ).rowcount)
        row = db.execute(
            "SELECT secret,last_step FROM account_mfa WHERE account_id=? AND last_step IS NOT NULL", (account_id,),
        ).fetchone()
        if row is None:
            return False
        step = self._time_step(row["secret"], code)
        if step is None or step <= row["last_step"]:
            return False
        db.execute("UPDATE account_mfa SET last_step=? WHERE account_id=?", (step, account_id))
        return True
