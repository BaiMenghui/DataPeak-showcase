"""Admission and signed anonymous sessions for the public demo."""
from collections import Counter, deque
from contextlib import contextmanager
from functools import lru_cache
import hmac
import re
import threading
import time
import uuid

from fastapi import HTTPException

from app.core.config import get_settings

COOKIE = "__Host-datapeak-demo"
PILOT_COOKIE = "__Host-datapeak-pilot-demo"
SESSION_SECONDS = 1800
_TOKEN = re.compile(r"([0-9a-f]{32})\.([0-9]{1,12})\.([0-9a-f]{64})")


def demo_session(token: str, key: str) -> tuple[str, str | None]:
    now = int(time.time())
    secret = key.encode()
    match = _TOKEN.fullmatch(token)
    if match:
        session, issued, signature = match.groups()
        expected = hmac.digest(secret, f"{session}.{issued}".encode("ascii"), "sha256").hex()
        if 0 <= now - int(issued) < SESSION_SECONDS and hmac.compare_digest(signature, expected):
            return session, None
    session = uuid.uuid4().hex
    body = f"{session}.{now}"
    return session, f"{body}.{hmac.digest(secret, body.encode('ascii'), 'sha256').hex()}"


class PublicDemoGate:
    """Bound total and per-session work before the Agent runs."""

    def __init__(self, per_session: int, total: int, concurrency: int) -> None:
        self._per_session = per_session
        self._total = total
        self._concurrency = concurrency
        self._recent = deque()
        self._counts = Counter()
        self._active = set()
        self._lock = threading.Lock()

    @contextmanager
    def admit(self, session: str):
        with self._lock:
            now = time.monotonic()
            while self._recent and now - self._recent[0][0] >= 60:
                _, expired = self._recent.popleft()
                self._counts[expired] -= 1
                if not self._counts[expired]:
                    del self._counts[expired]
            if (
                len(self._recent) >= self._total
                or self._counts[session] >= self._per_session
                or len(self._active) >= self._concurrency
                or session in self._active
            ):
                raise HTTPException(
                    status_code=429, detail="试用请求较多，请稍后重试。",
                    headers={"Retry-After": "10"},
                )
            self._recent.append((now, session))
            self._counts[session] += 1
            self._active.add(session)
        try:
            yield
        finally:
            with self._lock:
                self._active.remove(session)


@lru_cache
def get_public_demo_gate() -> PublicDemoGate:
    settings = get_settings()
    return PublicDemoGate(
        settings.public_demo_per_session_per_minute,
        settings.public_demo_requests_per_minute,
        settings.public_demo_concurrency,
    )
