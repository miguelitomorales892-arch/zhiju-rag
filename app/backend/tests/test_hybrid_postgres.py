"""真实PG/Qdrant检验三种检索的一致权限、筛选与失败契约。"""

from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import event, select, update
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.db.models import Document, DocumentChunk, IndexGeneration, User
from zhiju.file_rag.vector_store import VectorHit, VectorStore, VectorStoreError
from zhiju.knowledge_base import indexing

index_context = _index_context
upload_context = _upload_context


def publish(c: UploadContext, text: str, version: str | None) -> dict[str, str]:
    uid = c.upload(text.encode(), approve=True)
    c.process(uid)
    response = c.client.post(
        f"/uploads/{uid}/index", headers=c.admin, json={"product_version": version}
    )
    assert response.status_code == 202
    generation: dict[str, str] = response.json()
    indexing.process_index(c.engine, c.settings, UUID(generation["id"]))
    return generation


def test_candidate_read_preserves_rank_without_per_hit_queries(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    publish(c, "连接超时。", "1.0")
    publish(c, "连接恢复。", "2.0")
    with Session(c.engine) as session:
        first, second = session.scalars(
            select(DocumentChunk.id).order_by(DocumentChunk.id)
        )
    # 模拟检索顺序与主键相反，且中间夹有已失效的命中。
    hits = [VectorHit(second, 1.0), VectorHit(uuid4(), 0.9), VectorHit(first, 0.8)]
    body = {
        "query": "连接",
        "knowledge_base_ids": [str(c.kb)],
        "options": {"mode": "keyword", "rerank": False, "expand_context": False},
    }
    counts = []
    for candidates in (hits[:1], hits):
        calls = 0

        def count_query(*args: object) -> None:
            nonlocal calls
            calls += 1

        event.listen(c.engine, "before_cursor_execute", count_query)
        try:
            with patch.object(VectorStore, "search_keywords", return_value=candidates):
                response = c.client.post(
                    "/retrieval/search", headers=c.member, json=body
                )
        finally:
            event.remove(c.engine, "before_cursor_execute", count_query)
        assert response.status_code == 200
        counts.append(calls)
    assert counts[0] == counts[1]
    assert [row["chunk_id"] for row in response.json()["results"]] == [
        str(second),
        str(first),
    ]


def test_modes_filters_and_debug_authorization(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    known = publish(c, "连接超时 ERR_AUTH_401 请登录。", "2.0")
    publish(c, "连接超时 ERR_AUTH_403 无权访问。", None)
    body: dict[str, object] = {
        "query": "ERR_AUTH_401",
        "knowledge_base_ids": [str(c.kb)],
        "options": {
            "mode": "hybrid",
            "product_version": "2.0",
            "document_types": ["markdown"],
        },
    }
    for mode in ("vector", "keyword", "hybrid"):
        body["options"] = {
            "mode": mode,
            "product_version": "2.0",
            "document_types": ["markdown"],
        }
        response = c.client.post("/retrieval/search", headers=c.member, json=body)
        assert response.status_code == 200
        hits = response.json()["results"]
        assert len(hits) == 1 and hits[0]["generation_id"] == known["id"]
        assert hits[0]["product_version"] == "2.0"
        assert "vector_rank" not in hits[0]
    assert (
        c.client.post("/retrieval/debug", headers=c.member, json=body).status_code
        == 403
    )
    response = c.client.post("/retrieval/debug", headers=c.admin, json=body)
    assert response.status_code == 200
    assert response.json()["results"][0]["keyword_rank"] == 1
    body["options"] = {"mode": "keyword", "unknown_version": True}
    response = c.client.post("/retrieval/search", headers=c.member, json=body)
    assert all(hit["product_version"] is None for hit in response.json()["results"])
    body["options"] = {"product_version": "2.0", "unknown_version": True}
    assert (
        c.client.post("/retrieval/search", headers=c.member, json=body).status_code
        == 422
    )


def test_old_generation_requires_rebuild_and_lane_failure_is_not_empty(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    old = publish(c, "ERR_AUTH_401 重新登录。", None)
    body = {
        "query": "ERR_AUTH_401",
        "knowledge_base_ids": [str(c.kb)],
        "options": {"mode": "hybrid"},
    }
    with patch.object(
        VectorStore, "search_keywords", side_effect=VectorStoreError("关键词检索失败")
    ):
        assert (
            c.client.post("/retrieval/search", headers=c.member, json=body).status_code
            == 503
        )
    with Session(c.engine) as session, session.begin():
        session.execute(
            update(IndexGeneration)
            .where(IndexGeneration.id == UUID(old["id"]))
            .values(lexical_version=None)
        )
    assert (
        c.client.post("/retrieval/search", headers=c.member, json=body).status_code
        == 409
    )
    body["options"] = {"mode": "vector"}
    assert (
        c.client.post("/retrieval/search", headers=c.member, json=body).status_code
        == 200
    )
    response = c.client.post(
        f"/uploads/{old['upload_id']}/index",
        headers=c.admin,
        json={"document_id": old["document_id"]},
    )
    assert response.status_code == 202 and response.json()["id"] != old["id"]


def test_keyword_does_not_call_embedding_and_revocation_blocks_results(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    publish(c, "ERR_AUTH_401 请重新登录。", "1.0")
    body = {
        "query": "ERR_AUTH_401",
        "knowledge_base_ids": [str(c.kb)],
        "options": {"mode": "keyword"},
    }
    with patch(
        "zhiju.knowledge_base.retrieval.EmbeddingClient",
        side_effect=AssertionError("关键词不应调用Embedding"),
    ):
        assert (
            c.client.post("/retrieval/search", headers=c.other, json=body).status_code
            == 200
        )
    original = VectorStore.search_keywords

    def revoke(
        store: VectorStore, query: str, generations: list[UUID], limit: int
    ) -> list[object]:
        hits = original(store, query, generations, limit)
        with Session(c.engine) as session, session.begin():
            session.execute(
                update(User).where(User.username == "other").values(is_active=False)
            )
        return list(hits)

    with patch.object(VectorStore, "search_keywords", revoke):
        assert (
            c.client.post("/retrieval/search", headers=c.other, json=body).status_code
            == 403
        )


def test_incomplete_keyword_index_cannot_replace_published_generation(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    old = publish(c, "原版 ERR_AUTH_401", "1.0")
    upload = c.upload("候选 ERR_AUTH_403".encode(), approve=True)
    c.process(upload)
    response = c.client.post(
        f"/uploads/{upload}/index",
        headers=c.admin,
        json={"document_id": old["document_id"], "product_version": "2.0"},
    )
    candidate = UUID(response.json()["id"])
    with patch.object(VectorStore, "keyword_count", return_value=0):
        indexing.process_index(c.engine, c.settings, candidate)
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, candidate)
        doc = session.get(Document, UUID(old["document_id"]))
        assert item is not None and item.status == "failed"
        assert doc is not None and str(doc.current_generation_id) == old["id"]


def test_version_can_return_to_a_retired_value(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    old = publish(c, "ERR_AUTH_401 版本切换。", "1.0")
    for version in ("2.0", "1.0"):
        response = c.client.post(
            f"/uploads/{old['upload_id']}/index",
            headers=c.admin,
            json={"document_id": old["document_id"], "product_version": version},
        )
        assert response.status_code == 202
        candidate = UUID(response.json()["id"])
        assert str(candidate) != old["id"]
        indexing.process_index(c.engine, c.settings, candidate)
        with Session(c.engine) as session:
            doc = session.get(Document, UUID(old["document_id"]))
            item = session.get(IndexGeneration, candidate)
            assert doc is not None and doc.current_generation_id == candidate
            assert item is not None and item.product_version == version
            assert item.status == "published"


@pytest.mark.parametrize("lexical_version", [None, "unsupported-v0"])
@pytest.mark.parametrize("retry", [False, True])
def test_worker_rejects_incompatible_lexical_generation(
    index_context: tuple[UploadContext, QdrantClient],
    lexical_version: str | None,
    retry: bool,
) -> None:
    c, _ = index_context
    old = publish(c, "ERR_AUTH_401 保留当前版本。", "1.0")
    response = c.client.post(
        f"/uploads/{old['upload_id']}/index",
        headers=c.admin,
        json={"document_id": old["document_id"], "product_version": "2.0"},
    )
    assert response.status_code == 202
    candidate = UUID(response.json()["id"])
    assert response.json()["requires_lexical_rebuild"] is False
    with Session(c.engine) as session, session.begin():
        session.execute(
            update(IndexGeneration)
            .where(IndexGeneration.id == candidate)
            .values(
                lexical_version=lexical_version, status="failed" if retry else "queued"
            )
        )
    if retry:
        assert (
            c.client.post(
                f"/index-generations/{candidate}/retry", headers=c.admin
            ).status_code
            == 200
        )
    response = c.client.get(f"/index-generations/{candidate}", headers=c.admin)
    assert response.status_code == 200
    assert response.json()["requires_lexical_rebuild"] is True
    with patch("zhiju.knowledge_base.indexing.EmbeddingClient") as embedding:
        indexing.process_index(c.engine, c.settings, candidate)
        embedding.assert_not_called()
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, candidate)
        doc = session.get(Document, UUID(old["document_id"]))
        assert item is not None and item.status == "failed"
        assert item.lexical_version == lexical_version
        assert doc is not None and str(doc.current_generation_id) == old["id"]
