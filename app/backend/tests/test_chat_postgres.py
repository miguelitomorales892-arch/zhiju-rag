"""独立 PostgreSQL 验证问答身份、来源变更和重载后的任务恢复。"""

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import TracebackType
from typing import Self
from uuid import UUID

import pytest
from langchain_core.messages import BaseMessage
from qdrant_client import QdrantClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.auth.service import logout, resolve_session
from zhiju.chat import service
from zhiju.db.models import AuthSession, User
from zhiju.knowledge_base import index_cleanup, indexing
from zhiju.model_gateway.chat import ChatModelDelta
from zhiju.settings import Settings

upload_context = _upload_context
index_context = _index_context


def test_index_state_can_be_recovered_after_page_reload(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    generation = enqueue(c, b"Public technical documentation")
    path = f"/knowledge-bases/{c.kb}/index-generations"
    assert c.client.get(path, headers=c.member).status_code == 403
    response = c.client.get(path, headers=c.admin)
    assert response.status_code == 200
    assert response.json()[0]["id"] == generation["id"]
    assert response.json()[0]["status"] == "queued"


@pytest.mark.parametrize(
    "change", ["none", "disable", "logout", "expire", "idle_logout", "delete", "update"]
)
def test_chat_rechecks_session_and_current_evidence(
    index_context: tuple[UploadContext, QdrantClient],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    c, _ = index_context
    generation = enqueue(c, b"The retry delay is five seconds.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    token = c.other["Authorization"].split()[1]
    actor = resolve_session(c.engine, token)

    class Model:
        def __init__(self, settings: Settings) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            kind: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            pass

        async def stream(
            self, messages: list[BaseMessage]
        ) -> AsyncIterator[ChatModelDelta]:
            yield ChatModelDelta('{"status":"answered"}\n重试间隔为5秒。[E1]')
            if change == "disable":
                with Session(c.engine) as session, session.begin():
                    user = session.get(User, actor.id)
                    assert user is not None
                    user.is_active = False
            elif change in ("logout", "idle_logout"):
                logout(c.engine, token)
                if change == "idle_logout":
                    # 模型不再发字时也必须由周期检查中止，不能等到完成前才复查。
                    await asyncio.wait_for(asyncio.Event().wait(), timeout=5)
            elif change == "expire":
                with Session(c.engine) as session, session.begin():
                    session.execute(
                        update(AuthSession)
                        .where(AuthSession.user_id == actor.id)
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
            elif change == "delete":
                admin = resolve_session(c.engine, c.admin["Authorization"].split()[1])
                index_cleanup.delete_document(
                    c.engine, admin.id, UUID(str(generation["document_id"]))
                )
            elif change == "update":
                revised = await asyncio.to_thread(
                    enqueue,
                    c,
                    b"The retry delay is ten seconds.",
                    str(generation["document_id"]),
                )
                indexing.process_index(c.engine, c.settings, UUID(str(revised["id"])))

    monkeypatch.setattr(service, "ChatModelClient", Model)
    response = c.client.post(
        "/chat/stream",
        headers=c.other,
        json={"question": "重试间隔？", "knowledge_base_ids": [str(c.kb)]},
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    payloads = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    if change == "none":
        assert payloads[-1]["status"] == "answered"
        assert payloads[-1]["citation_ids"] == ["E1"]
    else:
        assert "event: done" not in response.text
        assert payloads[-1]["clear_evidence"] is True
        assert payloads[-1]["code"] == (
            "session_expired"
            if change in ("logout", "idle_logout", "expire", "disable")
            else "source_unavailable"
        )
