"""真实存储上的生命周期契约，外部向量值由既有fixture确定性提供。"""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import event, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue, search
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.auth.service import resolve_session
from zhiju.core.errors import ConflictError
from zhiju.db.models import (
    Document,
    DocumentChunk,
    DocumentUpload,
    IndexGeneration,
    KnowledgeBase,
    User,
)
from zhiju.file_rag.storage import source_path
from zhiju.file_rag.vector_store import VectorStore
from zhiju.knowledge_base import documents, index_cleanup, indexing

index_context = _index_context
upload_context = _upload_context


@pytest.mark.parametrize("read_kind", ["source", "search"])
def test_read_and_document_write_follow_library_before_document_lock_order(
    index_context: tuple[UploadContext, QdrantClient],
    read_kind: str,
) -> None:
    c, _ = index_context
    first, _ = versions(c)

    def read() -> int:
        if read_kind == "source":
            return c.client.get(
                f"/documents/{first['document_id']}/source?generation_id={first['id']}",
                headers=c.other,
            ).status_code
        return c.client.post(
            "/retrieval/search",
            headers=c.other,
            json={"query": "hello", "knowledge_base_ids": [str(c.kb)]},
        ).status_code

    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(c.engine) as session, session.begin():
            session.get(KnowledgeBase, c.kb, with_for_update=True)
            reader = pool.submit(read)
            for _ in range(100):
                with c.engine.connect() as probe:
                    waiting = probe.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'"
                        )
                    )
                if waiting:
                    break
                time.sleep(0.02)
            else:
                pytest.fail("来源读取没有进入库锁等待，竞争场景未建立")
            # 若读取已先锁文档，此处会形成反向锁依赖，至少一方死锁失败。
            assert (
                session.get(
                    Document, UUID(str(first["document_id"])), with_for_update=True
                )
                is not None
            )
        assert reader.result(timeout=10) == 200


def test_concurrent_updates_accept_only_one_candidate(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    first, _ = versions(c)
    ids = [c.upload(text, approve=True) for text in (b"parallel one", b"parallel two")]
    for uid in ids:
        c.process(uid)
    admin = resolve_session(c.engine, c.admin["Authorization"].split()[1])
    barrier = Barrier(2)

    def request(uid: UUID) -> str:
        barrier.wait(timeout=5)
        try:
            return str(
                indexing.request_index(
                    c.engine, c.settings, admin.id, uid, UUID(str(first["document_id"]))
                ).id
            )
        except ConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(request, ids))
    assert results.count("conflict") == 1


def test_failed_publication_recovers_after_expired_lease_without_duplicate_visibility(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, client = index_context
    first, current = versions(c)
    candidate = enqueue(c, b"recovered revision", str(first["document_id"]))
    gid = UUID(str(candidate["id"]))

    def fail(mapper: object, connection: object, target: DocumentChunk) -> None:
        raise SQLAlchemyError("injected publication failure")

    event.listen(DocumentChunk, "before_insert", fail)
    try:
        with pytest.raises(SQLAlchemyError):
            indexing.process_index(c.engine, c.settings, gid)
    finally:
        event.remove(DocumentChunk, "before_insert", fail)
    assert {hit["generation_id"] for hit in search(c)} == {current["id"]}
    with Session(c.engine) as session, session.begin():
        item = session.get(IndexGeneration, gid)
        assert item is not None
        item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    assert gid in indexing.pending_indexes(c.engine)
    indexing.process_index(c.engine, c.settings, gid)
    assert {hit["generation_id"] for hit in search(c)} == {str(gid)}
    store = VectorStore(client, "zhiju_" + str(candidate["space_signature"]), 2)
    assert store.count(gid) == 1 and store.keyword_count(gid) == 1


def test_history_rejects_unpublished_and_cross_document_generation(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    first, _ = versions(c)
    pending = enqueue(c, b"not yet public")
    for doc in (pending["document_id"], first["document_id"]):
        response = c.client.get(
            f"/documents/{doc}/source?generation_id={pending['id']}", headers=c.other
        )
        assert response.status_code == 404
        assert response.headers["cache-control"] == "no-store"
    indexing.process_index(c.engine, c.settings, UUID(str(pending["id"])))
    assert (
        c.client.get(
            f"/documents/{first['document_id']}/source?generation_id={pending['id']}",
            headers=c.other,
        ).status_code
        == 404
    )


def versions(c: UploadContext) -> tuple[dict[str, object], dict[str, object]]:
    first = enqueue(c, b"hello original revision")
    indexing.process_index(c.engine, c.settings, UUID(str(first["id"])))
    second = enqueue(c, b"hello revised content", str(first["document_id"]))
    indexing.process_index(c.engine, c.settings, UUID(str(second["id"])))
    return first, second


@pytest.mark.parametrize("restriction", ["delete", "archive", "disable"])
def test_history_retains_exact_source_but_never_bypasses_visibility(
    index_context: tuple[UploadContext, QdrantClient],
    restriction: str,
) -> None:
    c, _ = index_context
    first, second = versions(c)
    path = f"/documents/{first['document_id']}/source?generation_id={first['id']}"
    response = c.client.get(path, headers=c.other)
    assert response.status_code == 200
    assert response.text == "hello original revision"
    assert response.headers["X-Source-State"] == "historical"
    assert response.headers["Cache-Control"] == "no-store"
    assert {hit["generation_id"] for hit in search(c)} == {second["id"]}
    if restriction == "delete":
        assert (
            c.client.delete(
                f"/documents/{first['document_id']}", headers=c.admin
            ).status_code
            == 202
        )
    elif restriction == "archive":
        assert (
            c.client.patch(
                f"/knowledge-bases/{c.kb}", headers=c.admin, json={"status": "archived"}
            ).status_code
            == 200
        )
    else:
        with Session(c.engine) as session, session.begin():
            session.execute(
                update(User).where(User.username == "other").values(is_active=False)
            )
    assert c.client.get(path, headers=c.other).status_code in (401, 403, 404)


def test_rollback_checks_admin_expected_pointer_and_complete_index(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    first, second = versions(c)
    path = f"/index-generations/{first['id']}/rollback"
    body = {"expected_current_generation_id": second["id"]}
    assert c.client.post(path, headers=c.member, json=body).status_code == 403
    assert (
        c.client.post(
            path, headers=c.admin, json={"expected_current_generation_id": first["id"]}
        ).status_code
        == 409
    )
    with patch.object(VectorStore, "keyword_count", return_value=0):
        assert c.client.post(path, headers=c.admin, json=body).status_code == 409
    response = c.client.post(path, headers=c.admin, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "published"
    assert {hit["generation_id"] for hit in search(c)} == {first["id"]}
    assert c.client.post(path, headers=c.admin, json=body).status_code == 200
    second_source = c.client.get(
        f"/documents/{second['document_id']}/source?generation_id={second['id']}",
        headers=c.other,
    )
    assert second_source.text == "hello revised content"


@pytest.mark.parametrize(
    "interference",
    [
        "candidate",
        "incompatible",
        "delete_during_check",
        "publish_during_check",
        "disable_during_check",
    ],
)
def test_rollback_rejects_conflicts_and_rechecks_after_external_call(
    index_context: tuple[UploadContext, QdrantClient],
    interference: str,
) -> None:
    c, _ = index_context
    first, second = versions(c)
    if interference == "candidate":
        enqueue(c, b"third revision", str(first["document_id"]))
    elif interference == "incompatible":
        c.settings.embedding_model = "different-model"
    original = VectorStore.count

    def count(store: VectorStore, generation_id: UUID) -> int:
        value = original(store, generation_id)
        if generation_id != UUID(str(first["id"])):
            return value
        if interference == "delete_during_check":
            assert (
                c.client.delete(
                    f"/documents/{first['document_id']}", headers=c.admin
                ).status_code
                == 202
            )
        elif interference == "publish_during_check":
            newest = enqueue(
                c, b"concurrent published revision", str(first["document_id"])
            )
            indexing.process_index(c.engine, c.settings, UUID(str(newest["id"])))
        elif interference == "disable_during_check":
            with Session(c.engine) as session, session.begin():
                session.execute(
                    update(User).where(User.username == "admin").values(is_active=False)
                )
        return value

    with patch.object(VectorStore, "count", count):
        response = c.client.post(
            f"/index-generations/{first['id']}/rollback",
            headers=c.admin,
            json={"expected_current_generation_id": second["id"]},
        )
    expected = {"delete_during_check": 404, "disable_during_check": 403}.get(
        interference, 409
    )
    assert response.status_code == expected
    with Session(c.engine) as session:
        doc = session.get(Document, UUID(str(first["document_id"])))
        assert doc is not None
        assert doc.current_generation_id != UUID(str(first["id"]))


def make_due(c: UploadContext, generation_id: UUID) -> None:
    with Session(c.engine) as session, session.begin():
        item = session.get(IndexGeneration, generation_id)
        assert item is not None
        item.next_dispatch_at = datetime.now(UTC) - timedelta(seconds=1)


def test_cancel_during_vector_write_never_publishes_or_deletes_active_source(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, client = index_context
    first, current = versions(c)
    candidate = enqueue(c, b"cancelled third revision", str(first["document_id"]))
    gid = UUID(str(candidate["id"]))
    store = VectorStore(client, "zhiju_" + str(candidate["space_signature"]), 2)
    original = VectorStore.upsert

    def write_after_cancel(self: VectorStore, *args: object, **kwargs: object) -> None:
        response = c.client.post(f"/index-generations/{gid}/cancel", headers=c.admin)
        assert response.status_code == 200
        original(self, *args, **kwargs)  # type: ignore[arg-type]  # 保留真实方法签名的转发，仅注入竞争时点。

    with patch.object(VectorStore, "upsert", write_after_cancel):
        indexing.process_index(c.engine, c.settings, gid)
    assert (
        c.client.get(f"/index-generations/{gid}", headers=c.admin).json()["status"]
        == "cancelled"
    )
    assert store.count(gid) > 0
    make_due(c, gid)
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert store.count(gid) == 0
    # 清理完成后更迟的网络写入仍由保留的取消墓碑复扫，不恢复候选可见性。
    store.upsert(gid, [uuid4()], [[1.0, 0.0]], texts=["late cancelled write"])
    make_due(c, gid)
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert store.count(gid) == 0
    assert {hit["generation_id"] for hit in search(c)} == {current["id"]}
    assert source_path(c.settings.data_root, UUID(str(candidate["upload_id"]))).exists()
    assert (
        c.client.post(f"/index-generations/{gid}/cancel", headers=c.admin).status_code
        == 200
    )
    assert (
        c.client.post(f"/index-generations/{gid}/retry", headers=c.admin).status_code
        == 409
    )


def test_repeated_delete_does_not_postpone_cleanup_and_file_failure_is_observable(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    first, _ = versions(c)
    path = f"/documents/{first['document_id']}"
    assert c.client.delete(path, headers=c.admin).status_code == 202
    gid = UUID(str(first["id"]))
    make_due(c, gid)
    assert c.client.delete(path, headers=c.admin).status_code == 202
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, gid)
        assert item is not None and item.next_dispatch_at <= datetime.now(UTC)
    with patch.object(Path, "unlink", side_effect=OSError("injected file failure")):
        index_cleanup.cleanup_indexes(c.engine, c.settings)
    item_state = c.client.get(f"/index-generations/{gid}", headers=c.admin).json()
    assert item_state["status"] == "delete_failed"
    assert item_state["error_code"] == "source_cleanup_failed"
    make_due(c, gid)
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert not source_path(c.settings.data_root, UUID(str(first["upload_id"]))).exists()


def test_failed_library_original_cleanup_is_resumed_without_index_tasks(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    uid = c.upload(b"unindexed original", approve=True)
    c.process(uid)
    with patch.object(Path, "unlink", side_effect=OSError("injected file failure")):
        assert (
            c.client.delete(f"/knowledge-bases/{c.kb}", headers=c.admin).status_code
            == 409
        )
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert not source_path(c.settings.data_root, uid).exists()
    with Session(c.engine) as session:
        kb = session.get(KnowledgeBase, c.kb)
        assert kb is not None and kb.status == "deleted"


def test_parse_retry_cannot_reuse_old_workers_write_permission(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    uid = c.upload(b"original bytes", approve=True)
    entered, release = Event(), Event()
    calls = 0

    def read(root: Path, upload_id: UUID, content_hash: str, max_bytes: int) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            with Session(c.engine) as session, session.begin():
                item = session.get(DocumentUpload, uid)
                assert item is not None
                item.attempts = 3
                item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
            documents.pending_dispatches(c.engine)
            assert (
                c.client.post(f"/uploads/{uid}/retry", headers=c.admin).status_code
                == 200
            )
            pool.submit(c.process, uid)
            assert entered.wait(5)
            return "stale worker text"
        entered.set()
        assert release.wait(5)
        return "new worker text"

    with (
        ThreadPoolExecutor(max_workers=1) as pool,
        patch.object(documents, "read_text", read),
    ):
        try:
            c.process(uid)
            assert c.state(uid) == "processing"
        finally:
            release.set()
    with Session(c.engine) as session:
        item = session.get(DocumentUpload, uid)
        assert item is not None and item.parsed_text == "new worker text"


def test_active_admin_can_cancel_disabled_requesters_candidate(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    candidate = enqueue(c, b"pending candidate")
    with Session(c.engine) as session, session.begin():
        session.execute(
            update(User).where(User.username == "admin").values(is_active=False)
        )
        session.execute(
            update(User).where(User.username == "other").values(is_admin=True)
        )
    response = c.client.post(
        f"/index-generations/{candidate['id']}/cancel", headers=c.other
    )
    assert response.status_code == 200
