"""独立 PostgreSQL + Qdrant：发布、更新故障、权限和删除。"""

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_documents_postgres import context as _upload_context

from zhiju.db.models import Document, DocumentChunk, IndexGeneration, User
from zhiju.file_rag.vector_store import VectorStore
from zhiju.knowledge_base import index_cleanup, indexing
from zhiju.model_gateway.embeddings import EmbeddingError
from zhiju.settings import Settings

upload_context = _upload_context


class FakeEmbedding:
    """隔离网络，只检验业务生命周期，不声称测试语义质量。"""

    dimensions = 2

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0, 0.0] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0]


@contextmanager
def embedding_factory(settings: Settings) -> Iterator[FakeEmbedding]:
    yield FakeEmbedding()


@pytest.fixture
def index_context(
    upload_context: UploadContext, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[UploadContext, QdrantClient]]:
    """使用独立服务和虚构向量；Qdrant 内存模式不支持原生全文打分。"""
    c = upload_context
    c.settings.embedding_base_url = "https://example.test/v1"
    c.settings.embedding_model = "test"
    c.settings.embedding_dimensions = 2
    url = os.environ.get("ZHIJU_TEST_QDRANT_URL")
    if not url:
        pytest.skip("关键词发布校验需要隔离的真实Qdrant服务")
    assert url.startswith("http://127.0.0.1:")
    client = QdrantClient(
        url=url,
        api_key=os.environ["ZHIJU_TEST_QDRANT_KEY"],
        trust_env=False,
        check_compatibility=False,
    )
    with (
        patch.object(client, "close"),
        patch(
            "zhiju.knowledge_base.indexing.create_vector_client", return_value=client
        ),
        patch(
            "zhiju.knowledge_base.retrieval.create_vector_client", return_value=client
        ),
        patch(
            "zhiju.knowledge_base.index_cleanup.create_vector_client",
            return_value=client,
        ),
        patch(
            "zhiju.knowledge_base.index_lifecycle.create_vector_client",
            return_value=client,
        ),
        patch("zhiju.knowledge_base.indexing.EmbeddingClient", embedding_factory),
        patch("zhiju.knowledge_base.retrieval.EmbeddingClient", embedding_factory),
    ):
        yield c, client
    collection = "zhiju_" + indexing.space_signature(c.settings)
    if client.collection_exists(collection):
        client.delete_collection(collection)
    client.close()
    with c.engine.begin() as connection:
        for model in (DocumentChunk, IndexGeneration, Document):
            connection.execute(delete(model))


def enqueue(
    c: UploadContext, text: bytes, document_id: str | None = None
) -> dict[str, object]:
    uid = c.upload(text, approve=True)
    c.process(uid)
    response = c.client.post(
        f"/uploads/{uid}/index", headers=c.admin, json={"document_id": document_id}
    )
    assert response.status_code == 202, response.text
    result: dict[str, object] = response.json()
    return result


def search(c: UploadContext) -> list[dict[str, object]]:
    response = c.client.post(
        "/retrieval/search",
        headers=c.other,
        json={"query": "hello", "knowledge_base_ids": [str(c.kb)]},
    )
    assert response.status_code == 200, response.text
    result: list[dict[str, object]] = response.json()["results"]
    return result


def test_approved_upload_automatically_publishes_and_updates_once(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """模拟两次周期调度，不调用手动建索引接口，更新前旧版仍可检索。"""
    c, _ = index_context
    document_id = None
    for version in ("1.0", "2.0"):
        uid = c.upload(f"hello version {version}".encode())
        choice = {
            "decision": "approve",
            "document_id": document_id,
            "product_version": version,
        }
        for _ in range(2):
            approved = c.client.post(
                f"/uploads/{uid}/review", headers=c.admin, json=choice
            )
            assert approved.status_code == 200
        c.process(uid)
        assert c.client.get(f"/uploads/{uid}", headers=c.member).json()[
            "auto_index_pending"
        ]
        for _ in range(2):
            indexing.queue_approved_uploads(c.engine, c.settings)
        tasks = c.client.get(
            f"/knowledge-bases/{c.kb}/index-generations", headers=c.admin
        ).json()
        (task,) = (item for item in tasks if item["upload_id"] == str(uid))
        assert task["status"] == "queued" and task["product_version"] == version
        if document_id is not None:
            assert task["document_id"] == document_id
            assert search(c)[0]["generation_id"] != task["id"]
        document_id = task["document_id"]
        indexing.process_index(c.engine, c.settings, UUID(task["id"]))
        assert search(c)[0]["generation_id"] == task["id"]
        state = c.client.get(f"/uploads/{uid}", headers=c.member).json()
        assert state["index_status"] == "published" and not state["auto_index_pending"]


def test_auto_index_failure_leaves_manual_recovery(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    uid = c.upload(approve=True)
    c.process(uid)
    invalid = c.settings.model_copy(update={"embedding_dimensions": None})
    indexing.queue_approved_uploads(c.engine, invalid)
    state = c.client.get(f"/uploads/{uid}", headers=c.admin).json()
    assert (
        state["status"] == "parsed"
        and state["error_code"] == "auto_index_ConflictError"
    )
    assert not state["auto_index_pending"]
    indexing.queue_approved_uploads(c.engine, c.settings)
    assert not indexing.pending_indexes(c.engine)
    manual = c.client.post(f"/uploads/{uid}/index", headers=c.admin, json={})
    assert manual.status_code == 202
    assert c.client.get(f"/uploads/{uid}", headers=c.admin).json()["error_code"] is None


def test_publish_update_failure_and_delete(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, client = index_context
    first = enqueue(c, b"# First\nhello version one")
    generation_id = UUID(str(first["id"]))
    document_id = str(first["document_id"])
    assert search(c) == []
    indexing.process_index(c.engine, c.settings, generation_id)
    indexing.process_index(c.engine, c.settings, generation_id)
    hits = search(c)
    assert len(hits) == 1 and hits[0]["generation_id"] == str(generation_id)
    assert (
        VectorStore(client, "zhiju_" + str(first["space_signature"]), 2).count(
            generation_id
        )
        == 1
    )
    second = enqueue(c, b"# Second\nhello version two", document_id)
    with patch(
        "zhiju.knowledge_base.indexing.EmbeddingClient",
        side_effect=EmbeddingError("offline"),
    ):
        indexing.process_index(c.engine, c.settings, UUID(str(second["id"])))
    assert search(c)[0]["generation_id"] == str(generation_id)
    assert (
        c.client.post(
            f"/index-generations/{second['id']}/retry", headers=c.admin
        ).status_code
        == 200
    )
    indexing.process_index(c.engine, c.settings, UUID(str(second["id"])))
    assert search(c)[0]["generation_id"] == second["id"]
    assert (
        c.client.get(
            f"/documents/{document_id}/source?generation_id={generation_id}",
            headers=c.other,
        ).status_code
        == 200
    )
    assert (
        c.client.delete(f"/documents/{document_id}", headers=c.other).status_code == 403
    )
    assert (
        c.client.delete(f"/documents/{document_id}", headers=c.admin).status_code == 202
    )
    assert search(c) == []
    with Session(c.engine) as session, session.begin():
        for item in session.scalars(select(IndexGeneration)):
            item.next_dispatch_at = datetime.now(UTC) - timedelta(seconds=1)
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert (
        VectorStore(client, "zhiju_" + str(first["space_signature"]), 2).count(
            generation_id
        )
        == 0
    )


def test_rebuilding_shared_upload_reuses_the_requested_document_generation(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """同一原件也用于另一文档后，重建原文档不能重复排队计费。"""
    c, _ = index_context
    first = enqueue(c, b"shared source")
    other = enqueue(c, b"another document")
    for generation in (first, other):
        indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    path = f"/uploads/{first['upload_id']}/index"
    shared = c.client.post(
        path, headers=c.admin, json={"document_id": other["document_id"]}
    )
    assert shared.status_code == 202
    assert shared.json()["document_id"] == other["document_id"]
    repeated = c.client.post(
        path, headers=c.admin, json={"document_id": first["document_id"]}
    )
    assert repeated.status_code == 202
    assert repeated.json()["id"] == first["id"]


def test_revoked_admin_and_config_mismatch(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    first = enqueue(c, b"published source")
    indexing.process_index(c.engine, c.settings, UUID(str(first["id"])))
    c.settings.embedding_dimensions = 3
    response = c.client.post(
        "/retrieval/search",
        headers=c.other,
        json={"query": "test", "knowledge_base_ids": [str(c.kb)]},
    )
    assert response.status_code == 409
    c.settings.embedding_dimensions = 2
    second = enqueue(c, b"pending updated source", str(first["document_id"]))
    with Session(c.engine) as session, session.begin():
        admin = session.scalar(select(User).where(User.username == "admin"))
        assert admin is not None
        admin.is_admin = False
    indexing.process_index(c.engine, c.settings, UUID(str(second["id"])))
    assert search(c)[0]["generation_id"] == first["id"]


def test_lost_lease_never_publishes(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """向量写入后租约被抢占，旧 worker 不能更改新持有者状态。"""
    from uuid import uuid4

    c, _ = index_context
    first = enqueue(c, b"lease protected source")
    gid = UUID(str(first["id"]))
    original_upsert = VectorStore.upsert
    replacement = uuid4()

    def steal_lease(
        store: VectorStore,
        generation_id: UUID,
        ids: Sequence[UUID],
        vectors: Sequence[list[float]],
        *,
        texts: Sequence[str] | None = None,
    ) -> None:
        original_upsert(store, generation_id, ids, vectors, texts=texts)
        with Session(c.engine) as session, session.begin():
            item = session.get(IndexGeneration, gid)
            assert item is not None
            item.lease_token = replacement

    with patch.object(VectorStore, "upsert", steal_lease):
        indexing.process_index(c.engine, c.settings, gid)
    assert search(c) == []
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, gid)
        assert item is not None and item.lease_token == replacement
        assert item.status == "building"


def test_publish_transaction_failure_preserves_old_version(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """真实数据库发布事务失败，已写Qdrant候选也不能暴露。"""
    from sqlalchemy import event
    from sqlalchemy.exc import SQLAlchemyError

    c, _ = index_context
    first = enqueue(c, b"old available source")
    indexing.process_index(c.engine, c.settings, UUID(str(first["id"])))
    second = enqueue(c, b"unpublished new source", str(first["document_id"]))

    def fail_insert(mapper: object, connection: object, target: DocumentChunk) -> None:
        raise SQLAlchemyError("injected publish failure")

    event.listen(DocumentChunk, "before_insert", fail_insert)
    try:
        with pytest.raises(SQLAlchemyError):
            indexing.process_index(c.engine, c.settings, UUID(str(second["id"])))
    finally:
        event.remove(DocumentChunk, "before_insert", fail_insert)
    assert search(c)[0]["generation_id"] == first["id"]


def test_cleanup_failure_and_late_write_are_retried(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """删除先隐藏、清理失败可观察；后续扫描消除迟到写入。"""
    from uuid import uuid4

    from zhiju.db.models import DocumentUpload
    from zhiju.file_rag.storage import source_path
    from zhiju.file_rag.vector_store import VectorStoreError

    c, client = index_context
    first = enqueue(c, b"private cleanup source")
    gid = UUID(str(first["id"]))
    indexing.process_index(c.engine, c.settings, gid)
    assert (
        c.client.get(f"/knowledge-bases/{c.kb}/documents", headers=c.other).status_code
        == 200
    )
    c.client.delete(f"/documents/{first['document_id']}", headers=c.admin)

    def due() -> None:
        with Session(c.engine) as session, session.begin():
            item = session.get(IndexGeneration, gid)
            assert item is not None
            item.next_dispatch_at = datetime.now(UTC) - timedelta(seconds=1)

    due()
    with patch.object(VectorStore, "delete", side_effect=VectorStoreError("offline")):
        index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert (
        c.client.get(f"/index-generations/{gid}", headers=c.admin).json()["status"]
        == "delete_failed"
    )
    assert search(c) == []
    due()
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert not source_path(c.settings.data_root, UUID(str(first["upload_id"]))).exists()
    with Session(c.engine) as session:
        upload = session.get(DocumentUpload, UUID(str(first["upload_id"])))
        assert upload is not None and upload.parsed_text is None
    store = VectorStore(client, "zhiju_" + str(first["space_signature"]), 2)
    store.upsert(gid, [uuid4()], [[1.0, 0.0]])
    due()
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    assert store.count(gid) == 0


def test_disabled_during_query_is_rechecked(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """请求开始后停用账号，向量结果也不能返回正文。"""
    c, _ = index_context
    first = enqueue(c, b"protected active account")
    indexing.process_index(c.engine, c.settings, UUID(str(first["id"])))
    original = FakeEmbedding.embed_query

    def disable(embedding: FakeEmbedding, text: str) -> list[float]:
        with Session(c.engine) as session, session.begin():
            user = session.scalar(select(User).where(User.username == "other"))
            assert user is not None
            user.is_active = False
        return original(embedding, text)

    with patch.object(FakeEmbedding, "embed_query", disable):
        response = c.client.post(
            "/retrieval/search",
            headers=c.other,
            json={"query": "source", "knowledge_base_ids": [str(c.kb)]},
        )
    assert response.status_code == 403


def test_old_worker_cannot_fail_requeued_generation(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """调度器已经收回租约但新worker尚未领取时，旧worker也不能写失败状态。"""
    c, _ = index_context
    first = enqueue(c, b"queued lease window")
    gid = UUID(str(first["id"]))
    original = VectorStore.upsert

    def requeue(
        store: VectorStore,
        generation_id: UUID,
        ids: Sequence[UUID],
        vectors: Sequence[list[float]],
        *,
        texts: Sequence[str] | None = None,
    ) -> None:
        original(store, generation_id, ids, vectors, texts=texts)
        with Session(c.engine) as session, session.begin():
            item = session.get(IndexGeneration, gid)
            assert item is not None
            item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
        assert indexing.pending_indexes(c.engine) == [gid]

    with patch.object(VectorStore, "upsert", requeue):
        indexing.process_index(c.engine, c.settings, gid)
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, gid)
        assert item is not None and item.status == "queued"
        assert item.lease_token is None


def test_new_reference_serializes_with_last_reference_cleanup(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """新引用事务持有库/原件锁；清理必须等提交后重新读取共享引用。"""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, sleep

    from sqlalchemy import event, text
    from sqlalchemy.orm import UOWTransaction

    from zhiju.db.models import DocumentUpload
    from zhiju.file_rag.storage import source_path

    c, _ = index_context
    first = enqueue(c, b"shared immutable source")
    gid, uid = UUID(str(first["id"])), UUID(str(first["upload_id"]))
    indexing.process_index(c.engine, c.settings, gid)
    c.client.delete(f"/documents/{first['document_id']}", headers=c.admin)
    with Session(c.engine) as session, session.begin():
        old = session.get(IndexGeneration, gid)
        admin_id = session.scalar(select(User.id).where(User.username == "admin"))
        assert old is not None and admin_id is not None
        old.next_dispatch_at = datetime.now(UTC) - timedelta(seconds=1)
    reference_created, allow_commit = Event(), Event()

    def hold_new_reference(session: Session, flush_context: UOWTransaction) -> None:
        if any(isinstance(item, IndexGeneration) for item in session.new):
            reference_created.set()
            assert allow_commit.wait(10), "未释放新引用事务"

    event.listen(Session, "after_flush", hold_new_reference)
    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            creator = executor.submit(
                indexing.request_index, c.engine, c.settings, admin_id, uid
            )
            assert reference_created.wait(5)
            cleaner = executor.submit(
                index_cleanup.cleanup_indexes, c.engine, c.settings
            )
            deadline = monotonic() + 5
            try:
                while monotonic() < deadline:
                    with c.engine.connect() as connection:
                        waiting = connection.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock'"
                            )
                        )
                    if waiting:
                        break
                    sleep(0.01)
                else:
                    pytest.fail("清理事务未进入受控锁等待窗口")
            finally:
                allow_commit.set()
            replacement = creator.result(timeout=5)
            cleaner.result(timeout=5)
    finally:
        allow_commit.set()
        event.remove(Session, "after_flush", hold_new_reference)
    with Session(c.engine) as session:
        upload = session.get(DocumentUpload, uid)
        assert upload is not None and upload.status == "parsed"
        assert upload.parsed_text == "shared immutable source"
    assert source_path(c.settings.data_root, uid).exists()
    assert replacement.document_id != UUID(str(first["document_id"]))


def test_cleanup_task_lock_is_nonblocking(
    index_context: tuple[UploadContext, QdrantClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    """已有清理持锁时竞争任务立即退出，释放后只清理一代次。"""
    import importlib

    from sqlalchemy import text

    c, client = index_context
    monkeypatch.setenv("REDIS_PASSWORD", "test-only")
    monkeypatch.setenv("POSTGRES_DB", "worker_import_test")
    monkeypatch.setenv("POSTGRES_USER", "worker_import_test")
    monkeypatch.setenv("POSTGRES_PASSWORD", "test-only")
    worker = importlib.import_module("zhiju.tasks.worker")
    records = [enqueue(c, value) for value in (b"first cleanup", b"second cleanup")]
    for record in records:
        indexing.process_index(c.engine, c.settings, UUID(str(record["id"])))
        c.client.delete(f"/documents/{record['document_id']}", headers=c.admin)
    with Session(c.engine) as session, session.begin():
        for item in session.scalars(select(IndexGeneration)):
            item.next_dispatch_at = datetime.now(UTC) - timedelta(seconds=1)
    with (
        patch.object(worker, "Settings", return_value=c.settings),
        patch.object(worker, "create_database_engine", return_value=c.engine),
        patch.object(c.engine, "dispose"),
    ):
        with c.engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            connection.execute(text("SELECT pg_advisory_lock(7410290401)"))
            try:
                worker.cleanup_index_task()
                with Session(c.engine) as session:
                    assert list(session.scalars(select(IndexGeneration.status))) == [
                        "deleting",
                        "deleting",
                    ]
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(7410290401)"))
        worker.cleanup_index_task()
    with Session(c.engine) as session:
        states = list(session.scalars(select(IndexGeneration.status)))
        assert states.count("deleted") == 1 and states.count("deleting") == 1


def test_cleanup_client_acquisition_failure_preserves_source_for_retry(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    """同步版本探测失败也进入可重试状态，不提前删除原件或正文。"""
    from zhiju.db.models import DocumentUpload
    from zhiju.file_rag.storage import source_path
    from zhiju.file_rag.vector_store import VectorStoreError

    c, _ = index_context
    record = enqueue(c, b"source retained on client failure")
    gid, uid = UUID(str(record["id"])), UUID(str(record["upload_id"]))
    indexing.process_index(c.engine, c.settings, gid)
    c.client.delete(f"/documents/{record['document_id']}", headers=c.admin)

    def due() -> None:
        with Session(c.engine) as session, session.begin():
            item = session.get(IndexGeneration, gid)
            assert item is not None
            item.next_dispatch_at = datetime.now(UTC) - timedelta(seconds=1)

    due()
    with patch(
        "zhiju.knowledge_base.index_cleanup.create_vector_client",
        side_effect=VectorStoreError("version unavailable"),
    ):
        index_cleanup.cleanup_indexes(c.engine, c.settings)
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, gid)
        upload = session.get(DocumentUpload, uid)
        assert item is not None and item.status == "delete_failed"
        assert item.error_code == "vector_cleanup_failed"
        assert (
            upload is not None
            and upload.parsed_text == "source retained on client failure"
        )
        assert (
            session.scalar(
                select(DocumentChunk.id).where(DocumentChunk.generation_id == gid)
            )
            is not None
        )
    assert source_path(c.settings.data_root, uid).exists()
    due()
    index_cleanup.cleanup_indexes(c.engine, c.settings)
    with Session(c.engine) as session:
        item = session.get(IndexGeneration, gid)
        assert item is not None and item.status == "deleted"
        assert item.error_code is None
    assert not source_path(c.settings.data_root, uid).exists()
