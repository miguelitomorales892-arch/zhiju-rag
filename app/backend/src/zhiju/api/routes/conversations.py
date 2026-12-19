"""会话及记忆管理；管理员使用与其他账号相同的本人数据接口。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from zhiju.api.dependencies import CurrentUser, Database
from zhiju.api.schemas.conversations import (
    ConversationCreate,
    ConversationDetail,
    ConversationRename,
    ConversationView,
    MemoryList,
    MemorySetting,
    MemoryView,
    MemoryWrite,
    TurnView,
)
from zhiju.chat import private_store as store

router = APIRouter(tags=["私人会话与记忆"])


@router.get("/conversations")
def list_conversations(
    user: CurrentUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[ConversationView]:
    return [
        ConversationView.model_validate(row)
        for row in store.list_conversations(engine, user.id, offset, limit)
    ]


@router.post("/conversations", status_code=201)
def create_conversation(
    body: ConversationCreate, user: CurrentUser, engine: Database
) -> ConversationView:
    return ConversationView.model_validate(
        store.create_conversation(engine, user.id, body.title)
    )


@router.get("/conversations/{conversation_id}")
def read_conversation(
    conversation_id: UUID,
    user: CurrentUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ConversationDetail:
    row, turns = store.read_conversation(
        engine, user.id, conversation_id, offset, limit
    )
    return ConversationDetail(
        id=row.id,
        title=row.title,
        updated_at=row.updated_at,
        scope=row.scope,
        turns=[TurnView.model_validate(t) for t in turns],
    )


@router.patch("/conversations/{conversation_id}")
def rename_conversation(
    conversation_id: UUID, body: ConversationRename, user: CurrentUser, engine: Database
) -> ConversationView:
    return ConversationView.model_validate(
        store.rename_conversation(engine, user.id, conversation_id, body.title)
    )


@router.delete("/conversations/{conversation_id}", status_code=204)
def delete_conversation(
    conversation_id: UUID, user: CurrentUser, engine: Database
) -> None:
    store.delete_conversation(engine, user.id, conversation_id)


@router.get("/memories")
def read_memories(user: CurrentUser, engine: Database) -> MemoryList:
    enabled, rows = store.read_memories(engine, user.id)
    return MemoryList(
        auto_enabled=enabled, items=[MemoryView.model_validate(row) for row in rows]
    )


@router.patch("/memories/settings")
def set_auto_memory(
    body: MemorySetting, user: CurrentUser, engine: Database
) -> MemorySetting:
    store.set_auto_memory(engine, user.id, body.auto_enabled)
    return body


@router.post("/memories", status_code=201)
def save_memory(body: MemoryWrite, user: CurrentUser, engine: Database) -> MemoryView:
    return MemoryView.model_validate(store.save_memory(engine, user.id, body.content))


@router.patch("/memories/{memory_id}")
def edit_memory(
    memory_id: UUID, body: MemoryWrite, user: CurrentUser, engine: Database
) -> MemoryView:
    return MemoryView.model_validate(
        store.edit_memory(engine, user.id, memory_id, body.content)
    )


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: UUID, user: CurrentUser, engine: Database) -> None:
    store.delete_memory(engine, user.id, memory_id)
