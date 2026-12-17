"""真实PG/Qdrant边界，模拟重排以确定性触发排序、降级与撤权。"""

import json
from collections.abc import AsyncIterator, Sequence
from threading import Event
from types import TracebackType
from typing import Self
from unittest.mock import patch
from uuid import UUID

import pytest
from langchain_core.messages import BaseMessage
from qdrant_client import QdrantClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_hybrid_postgres import publish
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.auth.service import resolve_session
from zhiju.chat import service
from zhiju.db.models import Document, User
from zhiju.file_rag.vector_store import VectorHit, VectorStore
from zhiju.knowledge_base import indexing, retrieval
from zhiju.knowledge_base.retrieval_types import SearchOptions
from zhiju.model_gateway.chat import ChatModelDelta
from zhiju.model_gateway.rerank import RerankError, RerankResult
from zhiju.settings import Settings

index_context = _index_context
upload_context = _upload_context


def reverse_ranking(query: str, documents: Sequence[str]) -> RerankResult:
    return RerankResult([(i, float(i)) for i in reversed(range(len(documents)))])


def test_switch_changes_path_and_timeout_preserves_baseline(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    publish(c, "ERR_AUTH_401 请登录。", "1.0")
    publish(c, "ERR_AUTH_401 令牌过期。", "1.0")
    body = {
        "query": "ERR_AUTH_401",
        "knowledge_base_ids": [str(c.kb)],
        "options": {"mode": "hybrid", "rerank": False},
    }
    with patch("zhiju.knowledge_base.retrieval.RerankClient") as client:
        response = c.client.post("/retrieval/debug", headers=c.admin, json=body)
        assert response.status_code == 200
        client.assert_not_called()
        baseline = [hit["chunk_id"] for hit in response.json()["results"]]
        assert response.json()["rerank_status"] == "disabled"
        client.return_value.__enter__.return_value.rerank.side_effect = reverse_ranking
        body["options"] = {"mode": "hybrid", "rerank": True}
        response = c.client.post("/retrieval/debug", headers=c.admin, json=body)
        assert response.status_code == 200
        assert response.json()["rerank_status"] == "applied"
        assert [hit["chunk_id"] for hit in response.json()["results"]] == baseline[::-1]
        client.return_value.__enter__.return_value.rerank.side_effect = RerankError(
            "timeout", "重排超时"
        )
        response = c.client.post("/retrieval/search", headers=c.member, json=body)
        assert response.status_code == 200
        assert response.json()["rerank_status"] == "fallback_timeout"
        assert [hit["chunk_id"] for hit in response.json()["results"]] == baseline


@pytest.mark.parametrize("change", ["delete", "replace"])
def test_source_change_during_rerank_removes_candidates_and_expansion(
    index_context: tuple[UploadContext, QdrantClient],
    change: str,
) -> None:
    c, _ = index_context
    record = publish(c, "ERR_AUTH_401 请登录。", "1.0")

    def delete_during_call(query: str, documents: Sequence[str]) -> RerankResult:
        if change == "replace":
            replacement = enqueue(c, b"Updated source", record["document_id"])
            indexing.process_index(c.engine, c.settings, UUID(str(replacement["id"])))
            return reverse_ranking(query, documents)
        with Session(c.engine) as session, session.begin():
            session.execute(
                update(Document)
                .where(Document.id == UUID(record["document_id"]))
                .values(status="deleting")
            )
        return reverse_ranking(query, documents)

    with patch("zhiju.knowledge_base.retrieval.RerankClient") as client:
        client.return_value.__enter__.return_value.rerank.side_effect = (
            delete_during_call
        )
        response = c.client.post(
            "/retrieval/debug",
            headers=c.admin,
            json={
                "query": "ERR_AUTH_401",
                "knowledge_base_ids": [str(c.kb)],
                "options": {"mode": "keyword", "rerank": True, "expand_context": True},
            },
        )
    assert response.status_code == 200
    assert response.json()["results"] == []
    assert response.json()["candidates"] == []


def test_debug_preview_matches_evidence_sent_to_chat(
    index_context: tuple[UploadContext, QdrantClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    c, _ = index_context
    publish(c, "ERR_AUTH_401 请登录。", "1.0")
    options = {"mode": "keyword", "rerank": True, "expand_context": True}
    question = "ERR_AUTH_401"
    expected: list[dict[str, object]] = []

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
            assert json.loads(str(messages[1].content))["evidence"] == expected
            yield ChatModelDelta('{"status":"answered"}\n请登录。[E1]')

    monkeypatch.setattr(service, "ChatModelClient", Model)
    with patch("zhiju.knowledge_base.retrieval.RerankClient") as client:
        client.return_value.__enter__.return_value.rerank.side_effect = reverse_ranking
        debug = c.client.post(
            "/retrieval/debug",
            headers=c.admin,
            json={
                "query": question,
                "knowledge_base_ids": [str(c.kb)],
                "options": options,
            },
        )
        assert debug.status_code == 200
        expected = [
            {key: item[key] for key in ("id", "filename", "product_version", "text")}
            for item in debug.json()["context_preview"]
        ]
        assert expected
        response = c.client.post(
            "/chat/stream",
            headers=c.admin,
            json={
                "question": question,
                "knowledge_base_ids": [str(c.kb)],
                "options": options,
            },
        )
    assert response.status_code == 200
    assert "event: done" in response.text
    payloads = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    assert payloads[-1]["status"] == "answered"


def test_expansion_is_same_generation_original_slice(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    c.settings.index_chunk_size, c.settings.index_chunk_overlap = 120, 20
    c.settings.upload_max_bytes = 8192
    content = (
        "# 配置\n"
        + "重要前提：先备份配置。\n" * 15
        + "anchor_unique 参数默认6秒。\n"
        + "修改完成后需重启服务。\n" * 15
    )
    record = publish(c, content, "2.0")
    body = {
        "query": "anchor_unique",
        "knowledge_base_ids": [str(c.kb)],
        "top_k": 1,
        "options": {"mode": "keyword", "expand_context": False},
    }
    original = c.client.post("/retrieval/search", headers=c.member, json=body).json()[
        "results"
    ][0]
    body["options"] = {"mode": "keyword", "expand_context": True}
    expanded = c.client.post("/retrieval/search", headers=c.member, json=body).json()[
        "results"
    ][0]
    assert expanded["generation_id"] == record["id"]
    assert (
        expanded["text"] == content[expanded["start_offset"] : expanded["end_offset"]]
    )
    assert original["text"] in expanded["text"]
    assert len(expanded["text"]) > len(original["text"])


@pytest.mark.parametrize("phase", ["before", "after"])
def test_revocation_prevents_rerank_send_or_return(
    index_context: tuple[UploadContext, QdrantClient],
    phase: str,
) -> None:
    c, _ = index_context
    publish(c, "ERR_AUTH_401 请登录。", "1.0")
    original = VectorStore.search_keywords

    def disable() -> None:
        with Session(c.engine) as session, session.begin():
            session.execute(
                update(User).where(User.username == "other").values(is_active=False)
            )

    def search(
        store: VectorStore, query: str, ids: Sequence[UUID], limit: int
    ) -> list[VectorHit]:
        hits = original(store, query, ids, limit)
        if phase == "before":
            disable()
        return hits

    def rerank(query: str, documents: Sequence[str]) -> RerankResult:
        disable()
        return reverse_ranking(query, documents)

    with (
        patch.object(VectorStore, "search_keywords", search),
        patch("zhiju.knowledge_base.retrieval.RerankClient") as client,
    ):
        client.return_value.__enter__.return_value.rerank.side_effect = rerank
        response = c.client.post(
            "/retrieval/search",
            headers=c.other,
            json={
                "query": "ERR_AUTH_401",
                "knowledge_base_ids": [str(c.kb)],
                "options": {"mode": "keyword", "rerank": True},
            },
        )
        assert response.status_code == 403
        assert client.call_count == (0 if phase == "before" else 1)


def test_cancellation_is_not_converted_to_rerank_fallback(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    publish(c, "ERR_AUTH_401 请登录。", "1.0")
    actor = resolve_session(c.engine, c.admin["Authorization"].split()[1])
    cancelled = Event()

    def cancel(query: str, documents: Sequence[str]) -> RerankResult:
        cancelled.set()
        raise RerankError("timeout", "超时")

    with patch("zhiju.knowledge_base.retrieval.RerankClient") as client:
        client.return_value.__enter__.return_value.rerank.side_effect = cancel
        with pytest.raises(InterruptedError):
            retrieval.search_detailed(
                c.engine,
                c.settings,
                actor.id,
                "ERR_AUTH_401",
                [c.kb],
                5,
                options=SearchOptions(mode="keyword", rerank=True),
                cancelled=cancelled,
            )
