"""已发布代次的回退：先校验派生索引，再加锁复核并切换发布指针。"""

from uuid import UUID

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from zhiju.core.errors import ConflictError, NotFoundError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import Document, DocumentChunk, DocumentUpload, IndexGeneration
from zhiju.file_rag.lexical import LEXICAL_VERSION
from zhiju.file_rag.splitting import SPLITTING_VERSION
from zhiju.file_rag.vector_store import VectorStore, create_vector_client
from zhiju.knowledge_base import indexing
from zhiju.knowledge_base.documents import _lock_context
from zhiju.settings import Settings


def _rollback_target(
    session: Session,
    settings: Settings,
    actor_id: UUID,
    generation_id: UUID,
    expected_current_id: UUID,
) -> tuple[IndexGeneration, Document]:
    """复用文档写入锁序；调用前后都执行相同验证，防止校验期间撤权或删除。"""
    item = session.get(IndexGeneration, generation_id)
    document = session.get(Document, item.document_id) if item else None
    if item is None or document is None:
        raise NotFoundError("代次不存在")
    _lock_context(session, actor_id, document.knowledge_base_id, admin=True)
    session.refresh(document, with_for_update=True)
    session.refresh(item, with_for_update=True)
    if document.status != "active":
        raise NotFoundError("文档已删除或不可用")
    # 请求已成功时重复点击为无副作用返回；不会重新发布已清理对象。
    if document.current_generation_id == item.id and item.status == "published":
        return item, document
    if document.current_generation_id != expected_current_id:
        raise ConflictError("当前版本已改变，请刷新后重新选择")
    if item.status != "retired":
        raise ConflictError("仅可回退到仍保留的已发布旧代次")
    if session.scalar(
        select(IndexGeneration.id).where(
            IndexGeneration.document_id == document.id,
            IndexGeneration.status.in_(("queued", "building")),
        )
    ):
        raise ConflictError("文档正在构建新代次，请先完成或取消任务")
    if (
        item.space_signature != indexing.space_signature(settings)
        or item.splitting_version != SPLITTING_VERSION
        or item.lexical_version != LEXICAL_VERSION
        or item.chunk_size != settings.index_chunk_size
        or item.chunk_overlap != settings.index_chunk_overlap
    ):
        raise ConflictError("旧代次与当前索引配置不兼容，请从原件重建")
    upload = session.get(DocumentUpload, item.upload_id)
    count = session.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(
            DocumentChunk.generation_id == generation_id,
        )
    )
    if (
        upload is None
        or upload.status != "parsed"
        or not upload.parsed_text
        or item.chunk_count < 1
        or count != item.chunk_count
    ):
        raise ConflictError("旧代次原文或片段不完整，不能回退")
    return item, document


def rollback_generation(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    generation_id: UUID,
    expected_current_id: UUID,
) -> IndexGeneration:
    """管理员显式回退，任一检查失败时保持当前版本，外部调用不持有事务。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        target, document = _rollback_target(
            session, settings, actor_id, generation_id, expected_current_id
        )
        if document.current_generation_id == target.id:
            return target
    client = create_vector_client(settings)
    try:
        store = VectorStore(
            client, "zhiju_" + target.space_signature, target.dimensions
        )
        if (
            store.count(target.id) != target.chunk_count
            or store.keyword_count(target.id) != target.chunk_count
        ):
            raise ConflictError("旧代次检索索引不完整，请重新建立索引")
    finally:
        client.close()
    with Session(engine, expire_on_commit=False) as session, session.begin():
        target, document = _rollback_target(
            session, settings, actor_id, generation_id, expected_current_id
        )
        if document.current_generation_id != target.id:
            previous = session.get(IndexGeneration, document.current_generation_id)
            if previous is None or previous.status != "published":
                raise ConflictError("当前发布状态异常，不能回退")
            previous.status = "retired"
            target.status = "published"
            document.current_generation_id = target.id
            record_admin_action(session, actor_id, "回退索引", "索引代次", target.id)
        return target
