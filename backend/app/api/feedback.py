"""Feedback from the account page or a user's own analysis."""
import json
import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.auth import AccountRoute, account_store, signed_in_user
from app.core.config import get_settings
from app.core.public_demo import PublicDemoGate

router = APIRouter(prefix="/api/feedback", route_class=AccountRoute)
_gate = PublicDemoGate(per_session=5, total=60, concurrency=3)


class FeedbackSubmission(BaseModel):
    id: UUID
    category: Literal["wrong_result", "misunderstood", "slow", "interface", "suggestion"]
    source: Literal["analysis", "account"] = "analysis"
    turn_id: int | None = Field(default=None, ge=1, le=2**63 - 1)
    incident_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    note: str = Field(default="", max_length=1000)
    include_content: bool = False
    failed_question: str | None = Field(default=None, max_length=500)


def _receipt(row):
    return {"id": row["id"], "created_at": row["created_at"], "content_shared": bool(row["content_shared"])}


@router.post("", status_code=201)
def submit(body: FeedbackSubmission, request: Request, user: Annotated[dict | None, Depends(signed_in_user)]):
    if user is None:
        raise HTTPException(401, "请先登录")
    expected_account = request.headers.get("X-DataPeak-Account")
    if expected_account is not None and expected_account != user["id"]:
        raise HTTPException(401, "登录账号已切换")
    with _gate.admit(user["id"]), account_store().connection() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            """SELECT id,account_id,created_at,(shared_question IS NOT NULL OR shared_answer IS NOT NULL) AS content_shared
               FROM user_feedback WHERE id=?""", (body.id.hex,),
        ).fetchone()
        if existing:
            if existing["account_id"] != user["id"]:
                raise HTTPException(409, "反馈编号冲突，请重新打开反馈表单。")
            return _receipt(existing)
        incident, outcome, query_release = body.incident_id, None, None
        question = answer = None
        scene = "request_failure"
        if body.source == "account":
            scene = "account_feedback"
            incident = None
        elif body.turn_id is not None:
            scene = "saved_turn"
            turn = db.execute(
                """SELECT t.question,t.response FROM conversation_turns t
                   JOIN conversations c ON c.id=t.conversation_id WHERE t.id=? AND c.account_id=?""",
                (body.turn_id, user["id"]),
            ).fetchone()
            if turn is None:
                raise HTTPException(404, "该分析已不存在或不属于当前账号。")
            response = json.loads(turn["response"])
            incident = response.get("request_id") or response.get("incident_id")
            outcome = "unsupported" if response.get("response_type") == "unsupported" else response.get("status")
            query_release = response.get("release")
            if body.include_content:
                question = turn["question"]
                answer = ((response.get("report") or {}).get("conclusion") or response.get("answer") or "")[:2000]
        elif body.include_content and body.failed_question:
            question = body.failed_question.strip() or None
        now = int(time.time())
        config = get_settings()
        db.execute(
            """INSERT INTO user_feedback
               (id,account_id,category,scene,outcome,request_id,query_release,release,note,
                shared_question,shared_answer,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (body.id.hex, user["id"], body.category, scene, outcome, incident, query_release,
             config.release_revision or config.app_version, body.note.strip() or None, question, answer, now, now),
        )
    return {"id": body.id.hex, "created_at": now, "content_shared": question is not None or answer is not None}
