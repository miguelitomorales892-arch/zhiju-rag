"""真实隔离存储/检索和HTTP，模型替身验证澄清接续，不调用供应商。"""

import json
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self
from uuid import UUID

import pytest
from langchain_core.messages import BaseMessage
from qdrant_client import QdrantClient
from sqlalchemy import update
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.auth.service import resolve_session
from zhiju.chat import private_store, service, target_guard
from zhiju.chat.clarification import QuestionContext, SourceDependency
from zhiju.chat.followups import resolve_question
from zhiju.core.errors import NotFoundError
from zhiju.db.models import Document
from zhiju.knowledge_base import indexing
from zhiju.model_gateway.chat import ChatModelDelta
from zhiju.settings import Settings

upload_context = _upload_context
index_context = _index_context


def test_failed_new_topic_does_not_revive_previous_choice(
    upload_context: UploadContext,
) -> None:
    c = upload_context
    actor = resolve_session(c.engine, c.member["Authorization"].split()[1]).id
    conversation = private_store.create_conversation(c.engine, actor, "新话题").id
    scope: dict[str, object] = {"knowledge_base_ids": [str(c.kb)]}
    pending = QuestionContext(
        question="A或B的包装？", attribute="包装", options=["A", "B"]
    )
    turn = private_store.begin_turn(
        c.engine, actor, conversation, pending.question, scope
    )
    private_store.finish_turn(
        c.engine,
        actor,
        turn.id,
        pending.question,
        "needs_clarification",
        pending.notice(),
        [],
        pending.model_dump(),
    )
    new_topic = private_store.begin_turn(
        c.engine, actor, conversation, "解释SDK配置", scope
    )
    private_store.finish_turn(
        c.engine, actor, new_topic.id, "解释SDK配置", "failed", "", []
    )
    following = private_store.begin_turn(c.engine, actor, conversation, "2", scope)
    assert following.pending_target is None


@pytest.mark.parametrize("body", ["\n请确认对象。", "", "\n"])
def test_http_clarify_refresh_choose_and_resume(
    index_context: tuple[UploadContext, QdrantClient],
    monkeypatch: pytest.MonkeyPatch,
    body: str,
) -> None:
    c, _ = index_context
    generation = enqueue(c, b"A uses paper. B uses foil.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    payloads: list[dict[str, object]] = []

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
            payload = json.loads(str(messages[-1].content))
            payloads.append(payload)
            if "plan" in payload:
                assert payload["plan"]["anchor"] == "B"
                assert payload["plan"]["attribute"] == "包装材料"
                assert "包装材料" in payload["question"]
                yield ChatModelDelta(
                    json.dumps(
                        {
                            "status": "answered",
                            "target": "B",
                            "bridge": None,
                            "attribute": {
                                "owner": "B",
                                "value": "foil",
                                "evidence_id": "E1",
                                "quote": "B uses foil.",
                            },
                        }
                    )
                )
            else:
                yield ChatModelDelta(
                    '{"status":"needs_clarification","clarification":{"attribute":"包装材料","options":["A","B"]}}'
                    + body
                )

    monkeypatch.setattr(service, "ChatModelClient", Model)
    monkeypatch.setattr(target_guard, "ChatModelClient", Model)
    conversation = c.client.post("/conversations", headers=c.member, json={}).json()[
        "id"
    ]
    original = "A 或 B 的包装材料是什么？"

    def ask(question: str) -> dict[str, object]:
        response = c.client.post(
            "/chat/stream",
            headers=c.member,
            json={
                "question": question,
                "knowledge_base_ids": [str(c.kb)],
                "conversation_id": conversation,
            },
        )
        assert "event: done" in response.text, response.text
        result: dict[str, object] = json.loads(response.text.rsplit("data: ", 1)[1])
        return result

    initial = ask(original)
    assert initial["status"] == "needs_clarification"
    if not body.strip():
        assert initial["clarification_recovery"] == "metadata_only"
    saved = c.client.get(f"/conversations/{conversation}", headers=c.member).json()[
        "turns"
    ]
    assert "1. A" in saved[-1]["answer"] and "2. B" in saved[-1]["answer"]
    assert (
        c.client.get(f"/conversations/{conversation}", headers=c.other).status_code
        == 404
    )
    assert ask("3")["status"] == "needs_clarification"
    assert len(payloads) == 1
    result = ask("后者")
    assert result["status"] == "answered" and "foil" in str(result["answer"])
    assert "paper" not in str(result["answer"]) and len(payloads) == 2
    saved = c.client.get(f"/conversations/{conversation}", headers=c.member).json()[
        "turns"
    ]
    assert saved[-1]["question"] == "后者"
    assert original in saved[-1]["retrieval_question"]
    assert "用户确认对象：B" in saved[-1]["retrieval_question"]


def test_pending_state_scope_source_and_failed_turn_boundaries(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    generation = enqueue(c, b"A uses paper. B uses foil.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    actor = resolve_session(c.engine, c.member["Authorization"].split()[1]).id
    conversation = private_store.create_conversation(c.engine, actor, "澄清").id
    scope: dict[str, object] = {"knowledge_base_ids": [str(c.kb)]}
    pending = QuestionContext(
        question="A 和 B 的包装？", attribute="包装", options=["A", "B"]
    )
    turn = private_store.begin_turn(
        c.engine, actor, conversation, pending.question, scope
    )
    citations: list[dict[str, object]] = [
        {"document_id": generation["document_id"], "generation_id": generation["id"]}
    ]
    private_store.finish_turn(
        c.engine,
        actor,
        turn.id,
        pending.question,
        "needs_clarification",
        pending.notice(),
        citations,
        pending.model_dump(),
    )
    retry = private_store.begin_turn(c.engine, actor, conversation, "后者", scope)
    assert retry.pending_target == pending
    private_store.finish_turn(c.engine, actor, retry.id, "后者", "failed", "", [])
    retry = private_store.begin_turn(c.engine, actor, conversation, "后者", scope)
    assert retry.pending_target == pending
    private_store.finish_turn(c.engine, actor, retry.id, "后者", "cancelled", "", [])
    changed = private_store.begin_turn(
        c.engine,
        actor,
        conversation,
        "后者",
        {**scope, "options": {"product_versions": ["other"]}},
    )
    assert changed.pending_target is None
    private_store.finish_turn(c.engine, actor, changed.id, "后者", "cancelled", "", [])
    # 回到原范围也不能穿过已记录的新范围轮次继续旧选择。
    returned = private_store.begin_turn(c.engine, actor, conversation, "后者", scope)
    assert returned.pending_target is None
    private_store.finish_turn(c.engine, actor, returned.id, "后者", "cancelled", "", [])
    with c.engine.begin() as connection:
        connection.execute(
            update(Document)
            .where(Document.id == UUID(str(generation["document_id"])))
            .values(status="deleted")
        )
    _, rows = private_store.read_conversation(c.engine, actor, conversation, 0, 50)
    assert rows[0].status == "source_unavailable" and rows[0].target_context is None


def test_history_only_choices_keep_dependencies_after_selection(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """历史→无正文证据澄清→短选的来源链不能随新轮引用为空而丢失。"""
    c, _ = index_context
    generation = enqueue(c, b"A uses paper. B uses foil.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    actor = resolve_session(c.engine, c.member["Authorization"].split()[1]).id
    conversation = private_store.create_conversation(c.engine, actor, "历史依赖").id
    scope: dict[str, object] = {"knowledge_base_ids": [str(c.kb)]}
    dependency = SourceDependency(
        document_id=UUID(str(generation["document_id"])),
        generation_id=UUID(str(generation["id"])),
    )
    pair = (dependency.document_id, dependency.generation_id)
    original = "介绍A和B"
    first = private_store.begin_turn(c.engine, actor, conversation, original, scope)
    private_store.finish_turn(
        c.engine,
        actor,
        first.id,
        original,
        "answered",
        "来源中的A和B",
        [dependency.model_dump(mode="json")],
    )
    followup = private_store.begin_turn(
        c.engine, actor, conversation, "它的包装呢", scope
    )
    assert followup.history_sources[original] == [pair]
    target = QuestionContext(
        question="它的包装呢",
        attribute="包装",
        options=["A", "B"],
        source_dependencies=[dependency],
    )
    private_store.finish_turn(
        c.engine,
        actor,
        followup.id,
        target.question,
        "needs_clarification",
        target.notice(),
        [],
        target.model_dump(mode="json"),
    )
    selected = private_store.begin_turn(c.engine, actor, conversation, "2", scope)
    assert selected.pending_sources == [pair] and not selected.pending_citations
    confirmed = target.model_copy(update={"selected": "B"})
    private_store.finish_turn(
        c.engine,
        actor,
        selected.id,
        confirmed.query(),
        "insufficient_evidence",
        "本轮没有包装证据",
        [],
        confirmed.model_dump(mode="json"),
    )
    next_turn = private_store.begin_turn(c.engine, actor, conversation, "它呢", scope)
    assert next_turn.history_sources[confirmed.query()] == [pair]
    private_store.finish_turn(
        c.engine, actor, next_turn.id, "它呢", "cancelled", "", []
    )

    with c.engine.begin() as connection:
        connection.execute(
            update(Document)
            .where(Document.id == dependency.document_id)
            .values(status="deleted")
        )
    _, rows = private_store.read_conversation(c.engine, actor, conversation, 0, 50)
    assert all(row.status == "source_unavailable" for row in rows[:3])
    assert all(row.target_context is None for row in rows[:3])
    blocked = private_store.begin_turn(c.engine, actor, conversation, "2", scope)
    assert not blocked.history_sources and blocked.pending_target is None
    with pytest.raises(NotFoundError, match="来源"):
        private_store.finish_turn(
            c.engine,
            actor,
            blocked.id,
            target.question,
            "needs_clarification",
            target.notice(),
            [],
            target.model_dump(mode="json"),
        )
    private_store.finish_turn(c.engine, actor, blocked.id, "2", "failed", "", [])


def test_open_clarification_chain_survives_rounds_and_rechecks_sources(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """无target_context的开放补问也须恢复原问链，来源删除后整链隔离。"""
    c, _ = index_context
    generation = enqueue(c, b"Boreal API v2 supports local recovery.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    actor = resolve_session(c.engine, c.member["Authorization"].split()[1]).id
    conversation = private_store.create_conversation(c.engine, actor, "开放补问").id
    scope: dict[str, object] = {"knowledge_base_ids": [str(c.kb)]}
    source = (UUID(str(generation["document_id"])), UUID(str(generation["id"])))
    original = "它断线后如何恢复？"
    first = private_store.begin_turn(c.engine, actor, conversation, original, scope)
    private_store.finish_turn(
        c.engine,
        actor,
        first.id,
        original,
        "needs_clarification",
        "请补充产品名。",
        [],
        source_dependencies=[source],
    )
    second = private_store.begin_turn(
        c.engine, actor, conversation, "Boreal API", scope
    )
    assert second.pending_target is None
    assert second.clarification_history == (original,)
    assert second.clarification_sources == [source]
    private_store.finish_turn(
        c.engine,
        actor,
        second.id,
        resolve_question(
            "Boreal API", [], False, clarification_history=second.clarification_history
        ).query,
        "needs_clarification",
        "请补充版本。",
        [],
        source_dependencies=second.clarification_sources,
    )
    third = private_store.begin_turn(c.engine, actor, conversation, "v2", scope)
    assert third.clarification_history == ("Boreal API", original)
    private_store.finish_turn(
        c.engine,
        actor,
        third.id,
        resolve_question(
            "v2", [], False, clarification_history=third.clarification_history
        ).query,
        "answered",
        "存储替身正文，不用于事实判断。",
        [],
        source_dependencies=third.clarification_sources,
    )
    correction = private_store.begin_turn(
        c.engine, actor, conversation, "不是v2，是v3", scope
    )
    assert correction.history_is_chain
    assert correction.history == ["v2", "Boreal API", original]
    assert correction.history_sources[original] == [source]
    private_store.finish_turn(
        c.engine,
        actor,
        correction.id,
        resolve_question(
            "不是v2，是v3", correction.history, False, history_is_chain=True
        ).query,
        "needs_clarification",
        "请补充运行模式。",
        [],
        source_dependencies=correction.history_sources[original],
    )

    with c.engine.begin() as connection:
        connection.execute(
            update(Document).where(Document.id == source[0]).values(status="deleted")
        )
    hidden = private_store.begin_turn(c.engine, actor, conversation, "它呢？", scope)
    assert hidden.clarification_history is None and not hidden.history
    assert not hidden.clarification_sources and not hidden.history_sources
    private_store.finish_turn(c.engine, actor, hidden.id, "它呢？", "cancelled", "", [])
