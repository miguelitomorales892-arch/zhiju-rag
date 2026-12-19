"""先隐藏文档，后可恢复清理；保存墓碑以重复消除迟到写入。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from qdrant_client import QdrantClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session

from zhiju.auth.service import require_admin
from zhiju.core.errors import InvalidDocumentError, NotFoundError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import (
    Document,
    DocumentChunk,
    DocumentUpload,
    IndexGeneration,
    KnowledgeBase,
)
from zhiju.file_rag.storage import source_path
from zhiju.file_rag.vector_store import (
    VectorStore,
    VectorStoreError,
    create_vector_client,
)
from zhiju.settings import Settings


def hide_documents(session: Session, documents: list[Document]) -> None:
    """调用方已锁定库；保留旧租约到期时间，清理等在途请求结束。"""
    now = datetime.now(UTC)
    for document in documents:
        if document.status != "active":
            continue
        document.status, document.current_generation_id = "deleting", None
        for item in session.scalars(
            select(IndexGeneration)
            .where(IndexGeneration.document_id == document.id)
            .with_for_update()
        ):
            item.status, item.lease_token = "deleting", None
            item.next_dispatch_at = max(now, item.lease_until or now) + timedelta(
                seconds=60
            )


def delete_document(engine: Engine, actor_id: UUID, document_id: UUID) -> None:
    """删除请求只撤销可见性；物理完成由后台状态表示。"""
    with Session(engine) as session, session.begin():
        require_admin(session, actor_id)
        document = session.get(Document, document_id)
        if document is None:
            raise NotFoundError("文档不存在")
        session.get(KnowledgeBase, document.knowledge_base_id, with_for_update=True)
        session.refresh(document, with_for_update=True)
        if document.status == "active":
            record_admin_action(session, actor_id, "发起删除", "文档", document.id)
        hide_documents(session, [document])


def cleanup_indexes(engine: Engine, settings: Settings, batch_size: int = 50) -> None:
    """墓碑周期复扫处理迟到写入；删除失败明确保留并按分钟重试。"""
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        items = list(
            session.scalars(
                select(IndexGeneration)
                .where(
                    IndexGeneration.status.in_(
                        ("deleting", "delete_failed", "deleted", "cancelled")
                    ),
                    IndexGeneration.next_dispatch_at <= now,
                )
                .order_by(IndexGeneration.next_dispatch_at, IndexGeneration.id)
                .limit(batch_size)
                .with_for_update(skip_locked=True)
            )
        )
        pending = [
            (item.id, item.document_id, item.space_signature, item.dimensions)
            for item in items
        ]
        for queued_item in items:
            queued_item.next_dispatch_at = now + timedelta(seconds=60)
    client: QdrantClient | None = None
    try:
        for generation_id, document_id, signature, dimensions in pending:
            failed = False
            error_code = "vector_cleanup_failed"
            try:
                if client is None:
                    client = create_vector_client(settings)
                VectorStore(client, "zhiju_" + signature, dimensions).delete(
                    generation_id
                )
            except VectorStoreError:
                failed = True
            with Session(engine) as session, session.begin():
                document = session.get(Document, document_id)
                item = session.get(IndexGeneration, generation_id)
                assert document is not None and item is not None
                # 与创建引用统一为库→原件→文档→代次锁序；等锁后再查共享引用。
                session.get(
                    KnowledgeBase, document.knowledge_base_id, with_for_update=True
                )
                upload = session.get(
                    DocumentUpload, item.upload_id, with_for_update=True
                )
                session.refresh(document, with_for_update=True)
                session.refresh(item, with_for_update=True)
                if item.status == "cancelled":
                    # 取消候选只清理派生索引，不能影响当前文档或可重新使用的原件。
                    item.error_code = error_code if failed else None
                    if not failed:
                        session.execute(
                            delete(DocumentChunk).where(
                                DocumentChunk.generation_id == generation_id
                            )
                        )
                    continue
                if not failed:
                    # 同原件的其他逻辑文档仍有效时保留共享原件；其最后一个引用删除后再清理。
                    shared = session.scalar(
                        select(IndexGeneration.id)
                        .join(Document, Document.id == IndexGeneration.document_id)
                        .where(
                            IndexGeneration.upload_id == item.upload_id,
                            Document.id != document_id,
                            Document.status == "active",
                        )
                    )
                    if shared is None:
                        try:
                            source_path(settings.data_root, item.upload_id).unlink(
                                missing_ok=True
                            )
                        except OSError, InvalidDocumentError:
                            failed = True
                            error_code = "source_cleanup_failed"
                        if not failed and upload is not None:
                            upload.status, upload.parsed_text = "deleted", None
                item.status = "delete_failed" if failed else "deleted"
                item.error_code = error_code if failed else None
                if not failed:
                    session.execute(
                        delete(DocumentChunk).where(
                            DocumentChunk.generation_id == generation_id
                        )
                    )
                session.flush()
                remaining = session.scalar(
                    select(IndexGeneration.id).where(
                        IndexGeneration.document_id == document_id,
                        IndexGeneration.status != "deleted",
                    )
                )
                document.status = (
                    "delete_failed"
                    if failed
                    else ("deleting" if remaining else "deleted")
                )
    finally:
        if client is not None:
            client.close()
    # 无索引的库也可能在文件清理时失败，调度必须能独立重试该阶段。
    with Session(engine) as session, session.begin():
        for kb in session.scalars(
            select(KnowledgeBase)
            .where(KnowledgeBase.status.in_(("deleting", "delete_failed")))
            .with_for_update(skip_locked=True)
        ):
            unfinished = session.scalar(
                select(Document.id).where(
                    Document.knowledge_base_id == kb.id, Document.status != "deleted"
                )
            )
            if unfinished is None:
                upload_ids = session.scalars(
                    select(DocumentUpload.id).where(
                        DocumentUpload.knowledge_base_id == kb.id
                    )
                )
                try:
                    for upload_id in upload_ids:
                        source_path(settings.data_root, upload_id).unlink(
                            missing_ok=True
                        )
                    originals_remain = False
                except OSError, InvalidDocumentError:
                    originals_remain = True
                if not originals_remain:
                    kb.status = "deleted"
                else:
                    kb.status = "delete_failed"
