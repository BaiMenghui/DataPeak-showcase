"""Owner-scoped APIs for saved analysis conversations."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, StringConstraints

from app.agent.followup import NEW_TOPIC
from app.agent.graph import history_record, run_with_history
from app.api.auth import AccountRoute, account_store, signed_in_user
from app.api.request_ids import request_id
from app.api.routes import query_payload
from app.conversations import ConversationStore
from app.core.config import get_settings
from app.core.public_demo import get_public_demo_gate
from app.query_events import record_query

router = APIRouter(prefix="/api/conversations", route_class=AccountRoute)


def conversation_store(request: Request, user: Annotated[dict | None, Depends(signed_in_user)]) -> ConversationStore:
    if user is None:
        raise HTTPException(status_code=401, detail="请先登录")
    expected_account = request.headers.get("X-DataPeak-Account")
    if expected_account is not None and expected_account != user["id"]:
        raise HTTPException(status_code=401, detail="登录账号已切换")
    return ConversationStore(account_store(), user["id"])


Store = Annotated[ConversationStore, Depends(conversation_store)]


class NewConversation(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] = "新分析"


class NewTurn(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


def _missing() -> HTTPException:
    return HTTPException(status_code=404, detail="会话不存在")


@router.post("", status_code=201)
def create(body: NewConversation, store: Store):
    return store.create(body.title)


@router.get("")
def list_conversations(store: Store, limit: Annotated[int, Query(ge=1, le=100)] = 30,
                       offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0):
    rows = store.list_for_owner(limit + 1, offset)
    return {"items": rows[:limit], "next_offset": offset + limit if len(rows) > limit else None}


@router.get("/{conversation_id}")
def detail(conversation_id: UUID, store: Store, limit: Annotated[int, Query(ge=1, le=100)] = 50,
           before: Annotated[int | None, Query(ge=1, le=2**63 - 1)] = None):
    result = store.detail(conversation_id.hex, limit, before)
    if result is None:
        raise _missing()
    return result


@router.post("/{conversation_id}/query", status_code=201)
def query(conversation_id: UUID, body: NewTurn, store: Store, request: Request):
    conversation_key = conversation_id.hex
    identifier = request_id(request)
    with get_public_demo_gate().admit(f"account:{store.account_id}"):
        snapshot = store.context(conversation_key)
        if snapshot is None:
            raise _missing()
        version, history = snapshot
        result = run_with_history(body.question, identifier, conversation_key, history)
        payload = {
            **query_payload(result, public_demo=True, identifier=identifier),
            "request_id": identifier,
            "release": get_settings().release_revision or None,
        }
        message = store.add_turn(
            conversation_key,
            version,
            question=body.question,
            response=payload,
            context=history_record(body.question, result),
            resets_context=bool(NEW_TOPIC.match(body.question)),
        )
    if message is None:
        raise HTTPException(status_code=409, detail="会话已被修改或删除，请刷新后重试")
    record_query(store.account_id, result, message["response"]["status"])
    return message


@router.delete("/{conversation_id}", status_code=204)
def delete(conversation_id: UUID, store: Store):
    if not store.delete(conversation_id.hex):
        raise _missing()
    return Response(status_code=204)
