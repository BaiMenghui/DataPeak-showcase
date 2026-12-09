"""Account-owned analysis conversations backed by the application database."""
import json
import time
from uuid import uuid4

from fastapi.encoders import jsonable_encoder

from app.accounts import AccountStore
from app.agent.session import MAX_HISTORY

_COLUMNS = "id, title, created_at, updated_at"


class ConversationStore:
    def __init__(self, accounts: AccountStore, account_id: str):
        self.accounts = accounts
        self.account_id = account_id

    def create(self, title: str) -> dict:
        now = int(time.time())
        row = {"id": uuid4().hex, "title": title, "created_at": now, "updated_at": now}
        with self.accounts.connection() as db:
            db.execute(
                "INSERT INTO conversations (id, account_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (row["id"], self.account_id, title, now, now),
            )
        return row

    def list_for_owner(self, limit: int, offset: int) -> list[dict]:
        with self.accounts.connection() as db:
            rows = db.execute(
                f"""SELECT {_COLUMNS} FROM conversations WHERE account_id = ?
                    ORDER BY updated_at DESC, id DESC LIMIT ? OFFSET ?""",
                (self.account_id, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def detail(self, conversation_id: str, limit: int, before: int | None) -> dict | None:
        with self.accounts.connection() as db:
            db.execute("BEGIN")
            conversation = db.execute(
                f"SELECT {_COLUMNS} FROM conversations WHERE id = ? AND account_id = ?",
                (conversation_id, self.account_id),
            ).fetchone()
            if conversation is None:
                return None
            rows = db.execute(
                """SELECT id, question, response, created_at FROM conversation_turns
                   WHERE conversation_id = ? AND (? IS NULL OR id < ?)
                   ORDER BY id DESC LIMIT ?""",
                (conversation_id, before, before, limit + 1),
            ).fetchall()
        messages = [
            {**dict(row), "response": json.loads(row["response"])} for row in reversed(rows[:limit])
        ]
        return {
            **dict(conversation),
            "messages": messages,
            "next_before": messages[0]["id"] if len(rows) > limit else None,
        }

    def context(self, conversation_id: str) -> tuple[int, list[dict]] | None:
        with self.accounts.connection() as db:
            db.execute("BEGIN")
            conversation = db.execute(
                "SELECT version FROM conversations WHERE id = ? AND account_id = ?",
                (conversation_id, self.account_id),
            ).fetchone()
            if conversation is None:
                return None
            rows = db.execute(
                """SELECT context, resets_context FROM conversation_turns
                   WHERE conversation_id = ? AND (context IS NOT NULL OR resets_context = 1)
                   ORDER BY id DESC LIMIT ?""",
                (conversation_id, MAX_HISTORY),
            ).fetchall()
        history = []
        for row in rows:
            if row["context"] is not None:
                history.append(json.loads(row["context"]))
            if row["resets_context"]:
                break
        return conversation["version"], list(reversed(history))

    def add_turn(
        self, conversation_id: str, version: int, *, question: str, response: dict,
        context: dict | None, resets_context: bool,
    ) -> dict | None:
        now = int(time.time())
        public_result = jsonable_encoder(response)
        saved_context = json.dumps(jsonable_encoder(context), ensure_ascii=False) if context is not None else None
        with self.accounts.connection() as db:
            changed = db.execute(
                """UPDATE conversations SET updated_at = ?, version = version + 1
                   WHERE id = ? AND account_id = ? AND version = ?""",
                (now, conversation_id, self.account_id, version),
            )
            if not changed.rowcount:
                return None
            new_turn = db.execute(
                """INSERT INTO conversation_turns (conversation_id, question, response, context, resets_context, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (conversation_id, question, json.dumps(public_result, ensure_ascii=False), saved_context, resets_context, now),
            )
            turn_id = new_turn.lastrowid
        return {"id": turn_id, "question": question, "response": public_result, "created_at": now}

    def delete(self, conversation_id: str) -> bool:
        with self.accounts.connection() as db:
            removed = db.execute(
                "DELETE FROM conversations WHERE id = ? AND account_id = ?",
                (conversation_id, self.account_id),
            )
            return bool(removed.rowcount)
