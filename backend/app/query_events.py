"""Record aggregate-friendly query metadata without copying questions or results."""
import logging
import sqlite3
import time

from app.accounts import AccountStore
from app.core.config import get_settings

logger = logging.getLogger(__name__)


def record_query(account_id: str, result: dict, status: str) -> None:
    settings = get_settings()
    if settings.account_db_path is None:
        return
    intent = result.get("intent") or {}
    kind = "daily" if intent.get("analysis_kind") == "daily_report" else "query"
    if intent.get("analysis_kind") == "period_report":
        kind = "weekly" if intent.get("time_range") == "本周" else "monthly"
    try:
        with AccountStore(settings.account_db_path).connection() as db:
            db.execute("""INSERT INTO query_events (account_id,kind,status,duration_ms,created_at)
                           VALUES (?,?,?,?,?)""", (account_id, kind, status,
                           int(result.get("total_duration_ms", 0)), int(time.time())))
    except sqlite3.Error:
        logger.warning("query_event_record_failed")
