"""索引任务的持久排队、租约与原子发布；外部调用不占用数据库事务。"""

import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4, uuid5

from sqlalchemy import Engine, delete, or_, select, update
from sqlalchemy.orm import Session

from zhiju.auth.service import require_admin
from zhiju.core.errors import ConflictError, ForbiddenError, NotFoundError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import (
    Document,
    DocumentChunk,
    DocumentUpload,
    IndexGeneration,
)
from zhiju.file_rag.lexical import LEXICAL_VERSION
from zhiju.file_rag.splitting import SPLITTING_VERSION, split_text
from zhiju.file_rag.vector_store import (
    VectorStore,
    VectorStoreError,
    create_vector_client,
)
from zhiju.knowledge_base.documents import _lock_context
from zhiju.model_gateway.configuration import config_version
from zhiju.model_gateway.embeddings import (
    EMBEDDING_PREPROCESSING_VERSION,
    EmbeddingClient,
    EmbeddingError,
)
from zhiju.settings import Settings


def space_signature(settings: Settings) -> str:
    """密钥轮换不改变空间；模型地址、模型、维度和预处理变化必须重建。"""
    if (
        settings.embedding_dimensions is None
        or settings.index_chunk_overlap >= settings.index_chunk_size
    ):
        raise ConflictError("索引配置不完整或切分参数无效")
    value = [
        settings.embedding_base_url.rstrip("/"),
        settings.embedding_model,
        settings.embedding_dimensions,
        EMBEDDING_PREPROCESSING_VERSION,
    ]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def request_index(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    upload_id: UUID,
    document_id: UUID | None = None,
    *,
    product_version: str | None = None,
    automatic: bool = False,
) -> IndexGeneration:
    """审批自动入库和管理员手动建索引共用同一套权限、去重和版本切换规则。"""
    signature = space_signature(settings)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        upload = session.get(DocumentUpload, upload_id)
        if upload is None:
            raise NotFoundError("申请不存在")
        _lock_context(session, actor_id, upload.knowledge_base_id, admin=True)
        session.refresh(upload, with_for_update=True)
        if upload.status != "parsed" or upload.reviewed_by is None:
            raise ConflictError("仅已批准且解析完成的原件可以索引")
        if automatic:
            request = upload.index_request
            if request is None or actor_id != (
                upload.quality_reviewed_by or upload.reviewed_by
            ):
                raise ConflictError("自动入库已处理或审批人已变更")
            target = request["document_id"]
            document_id = UUID(target) if target else None
            product_version = request["product_version"]
        # 清除待办和创建索引任务一同提交。手动操作先完成时，调度器不会再建一份。
        upload.index_request = None
        upload.error_code = None
        if upload.source_url is not None:
            product_version = product_version or upload.source_version
            if document_id is None:
                document_id = session.scalar(
                    select(Document.id)
                    .join(IndexGeneration, IndexGeneration.document_id == Document.id)
                    .join(
                        DocumentUpload, DocumentUpload.id == IndexGeneration.upload_id
                    )
                    .where(
                        Document.knowledge_base_id == upload.knowledge_base_id,
                        Document.status == "active",
                        DocumentUpload.source_url == upload.source_url,
                    )
                    .order_by(IndexGeneration.created_at.desc())
                )
        matching = select(IndexGeneration).where(
            IndexGeneration.upload_id == upload_id,
            IndexGeneration.space_signature == signature,
            IndexGeneration.chunk_size == settings.index_chunk_size,
            IndexGeneration.chunk_overlap == settings.index_chunk_overlap,
            IndexGeneration.splitting_version == SPLITTING_VERSION,
            IndexGeneration.lexical_version == LEXICAL_VERSION,
            IndexGeneration.product_version == product_version,
            # 退役代次不可作为幂等成功；切回旧版本需构建新候选并正常发布。
            IndexGeneration.status.in_(("queued", "building", "published", "failed")),
        )
        # 原件可以被多份文档复用，必须在选取最新代次之前限定目标文档。
        if document_id is not None:
            matching = matching.where(IndexGeneration.document_id == document_id)
        previous = session.scalar(
            matching.order_by(IndexGeneration.created_at.desc()).limit(1)
        )
        if previous is not None:
            return previous
        if document_id is None:
            document: Document | None = Document(
                knowledge_base_id=upload.knowledge_base_id,
                name=upload.source_title or upload.original_name,
            )
            session.add(document)
            session.flush()
        else:
            document = session.get(Document, document_id, with_for_update=True)
            if (
                document is None
                or document.knowledge_base_id != upload.knowledge_base_id
                or document.status != "active"
            ):
                raise NotFoundError("文档不存在或不可更新")
        assert document is not None
        candidate = session.scalar(
            select(IndexGeneration.id).where(
                IndexGeneration.document_id == document.id,
                IndexGeneration.status.in_(("queued", "building")),
            )
        )
        if candidate is not None:
            raise ConflictError("文档已有正在构建的代次")
        item = IndexGeneration(
            document_id=document.id,
            upload_id=upload.id,
            requested_by=actor_id,
            execution={
                "config_version": config_version(settings),
                "model": settings.embedding_model,
                "stage": "queued",
                "usage": None,
                "cost": "unknown",
            },
            space_signature=signature,
            dimensions=settings.embedding_dimensions,
            splitting_version=SPLITTING_VERSION,
            lexical_version=LEXICAL_VERSION,
            product_version=product_version,
            document_type={"md": "markdown", "htm": "html"}.get(
                upload.original_name.lower().rsplit(".", 1)[-1],
                upload.original_name.lower().rsplit(".", 1)[-1],
            ),
            chunk_size=settings.index_chunk_size,
            chunk_overlap=settings.index_chunk_overlap,
        )
        session.add(item)
        session.flush()
        if not automatic:
            record_admin_action(session, actor_id, "建立索引", "索引代次", item.id)
        return item


def list_generations(
    engine: Engine, actor_id: UUID, knowledge_base_id: UUID
) -> list[IndexGeneration]:
    """管理员恢复最近100项索引状态，页面刷新不依赖浏览器保存的任务 ID。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        require_admin(session, actor_id)
        return list(
            session.scalars(
                select(IndexGeneration)
                .join(Document, Document.id == IndexGeneration.document_id)
                .where(Document.knowledge_base_id == knowledge_base_id)
                .order_by(IndexGeneration.created_at.desc())
                .limit(100)
            )
        )


def get_generation(
    engine: Engine, actor_id: UUID, generation_id: UUID
) -> IndexGeneration:
    """状态入口仍复核管理员身份，避免使用路由之前的角色快照。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        require_admin(session, actor_id)
        item = session.get(IndexGeneration, generation_id)
        if item is None:
            raise NotFoundError("索引代次不存在")
        return item


def retry_generation(
    engine: Engine, actor_id: UUID, generation_id: UUID
) -> IndexGeneration:
    """显式重试失败代次，保持确定性片段 ID。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        item = session.get(IndexGeneration, generation_id)
        document = session.get(Document, item.document_id) if item else None
        if item is None or document is None:
            raise NotFoundError("索引代次不存在")
        _lock_context(session, actor_id, document.knowledge_base_id, admin=True)
        session.refresh(document, with_for_update=True)
        session.refresh(item, with_for_update=True)
        if document.status != "active" or item.status != "failed":
            raise ConflictError("仅可重试有效文档的失败代次")
        if session.scalar(
            select(IndexGeneration.id).where(
                IndexGeneration.document_id == document.id,
                IndexGeneration.status.in_(("queued", "building")),
            )
        ):
            raise ConflictError("文档已有正在构建的代次")
        item.status, item.attempts, item.error_code = "queued", 0, None
        item.next_dispatch_at = datetime.now(UTC)
        record_admin_action(session, actor_id, "重试索引", "索引代次", item.id)
        return item


def queue_approved_uploads(engine: Engine, settings: Settings) -> None:
    """解析或复核完成后由调度器接续，重启不会漏掉审批与索引之间的申请。"""
    with Session(engine) as session:
        ready = session.execute(
            select(
                DocumentUpload.id,
                DocumentUpload.reviewed_by,
                DocumentUpload.quality_reviewed_by,
            )
            .where(
                DocumentUpload.status == "parsed",
                DocumentUpload.index_request.is_not(None),
            )
            .order_by(DocumentUpload.created_at)
            .limit(50)
        ).all()
    for upload_id, reviewer, quality_reviewer in ready:
        try:
            actor_id = quality_reviewer or reviewer
            if actor_id is None:
                raise ForbiddenError("缺少审批人")
            request_index(engine, settings, actor_id, upload_id, automatic=True)
        except (ConflictError, ForbiddenError, NotFoundError) as error:
            # 配置、授权或更新目标失效时保留解析结果，让管理员修正后手动入库。
            with engine.begin() as connection:
                connection.execute(
                    update(DocumentUpload)
                    .where(
                        DocumentUpload.id == upload_id,
                        DocumentUpload.status == "parsed",
                        DocumentUpload.index_request.is_not(None),
                    )
                    .values(
                        index_request=None,
                        error_code=f"auto_index_{type(error).__name__}",
                    )
                )


def pending_indexes(engine: Engine) -> list[UUID]:
    """租约超时最多三次；领取时更换 token，迟到 worker 无权发布。"""
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        records = session.scalars(
            select(IndexGeneration)
            .where(
                or_(
                    (IndexGeneration.status == "queued")
                    & (IndexGeneration.next_dispatch_at <= now),
                    (IndexGeneration.status == "building")
                    & (IndexGeneration.lease_until <= now),
                )
            )
            .limit(50)
            .with_for_update(skip_locked=True)
        )
        result = []
        for item in records:
            item.lease_token = None
            if item.attempts >= 3:
                item.status, item.error_code = "failed", "worker_interrupted"
                continue
            item.status = "queued"
            item.next_dispatch_at = now + timedelta(seconds=30)
            result.append(item.id)
        return result


def cancel_generation(
    engine: Engine, actor_id: UUID, generation_id: UUID
) -> IndexGeneration:
    """取消未发布候选并撤销租约；保留原件，后台清理迟到向量写入。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        item = session.get(IndexGeneration, generation_id)
        document = session.get(Document, item.document_id) if item else None
        if item is None or document is None:
            raise NotFoundError("索引代次不存在")
        # 管理操作依据当前维护者授权，不要求已停用的原请求人仍有效。
        _lock_context(session, actor_id, document.knowledge_base_id, admin=True)
        session.refresh(document, with_for_update=True)
        session.refresh(item, with_for_update=True)
        if document.status != "active":
            raise ConflictError("文档已不可用")
        if item.status == "cancelled":
            return item
        if item.status not in ("queued", "building", "failed"):
            raise ConflictError("当前代次不能取消")
        now = datetime.now(UTC)
        item.status, item.lease_token, item.error_code = "cancelled", None, None
        item.next_dispatch_at = max(now, item.lease_until or now) + timedelta(
            seconds=60
        )
        record_admin_action(session, actor_id, "取消索引", "索引代次", item.id)
        return item


def _task_context(
    session: Session, generation_id: UUID
) -> tuple[IndexGeneration, Document]:
    item = session.get(IndexGeneration, generation_id)
    if item is None:
        raise NotFoundError("索引代次不存在")
    document = session.get(Document, item.document_id)
    assert document is not None
    _lock_context(session, item.requested_by, document.knowledge_base_id, admin=True)
    session.refresh(document, with_for_update=True)
    session.refresh(item, with_for_update=True)
    if document.status != "active":
        raise ConflictError("文档已不可用")
    return item, document


def _heartbeat(
    engine: Engine, settings: Settings, generation_id: UUID, token: UUID
) -> None:
    with Session(engine) as session, session.begin():
        item, _ = _task_context(session, generation_id)
        if (
            item.status != "building"
            or item.lease_token != token
            or item.lease_until is None
            or item.lease_until <= datetime.now(UTC)
        ):
            raise ConflictError("任务租约已失效")
        item.lease_until = datetime.now(UTC) + timedelta(
            seconds=settings.index_lease_seconds
        )


def process_index(engine: Engine, settings: Settings, generation_id: UUID) -> None:
    """完整向量校验后才切换指针；任何失败都保留旧代次可见性。"""
    from threading import Event

    from zhiju.chat.budget import DeepBudget
    from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded

    token = uuid4()
    claimed = False
    started = time.monotonic()
    stage = "claiming"
    try:
        with Session(engine) as session, session.begin():
            item, _ = _task_context(session, generation_id)
            if item.status != "queued":
                return
            if (
                item.space_signature != space_signature(settings)
                or item.splitting_version != SPLITTING_VERSION
                or item.lexical_version != LEXICAL_VERSION
            ):
                raise ConflictError("索引配置已改变，请建立新代次")
            upload = session.get(DocumentUpload, item.upload_id)
            if (
                upload is None
                or upload.status != "parsed"
                or upload.parsed_text is None
            ):
                raise ConflictError("原件解析状态不可用")
            content, markdown = (
                upload.parsed_text,
                not upload.original_name.lower().endswith(".txt"),
            )
            native_format = upload.original_name.lower().endswith(
                (".pdf", ".docx", ".html", ".htm")
            )
            size, overlap, signature, dimensions = (
                item.chunk_size,
                item.chunk_overlap,
                item.space_signature,
                item.dimensions,
            )
            item.status, item.lease_token = "building", token
            actor_id = item.requested_by
            item.attempts += 1
            item.lease_until = datetime.now(UTC) + timedelta(
                seconds=settings.index_lease_seconds
            )
        claimed = True
        stage = "splitting"
        chunks = split_text(
            content,
            markdown=markdown,
            native_format=native_format,
            chunk_size=size,
            chunk_overlap=overlap,
        )
        if not chunks:
            raise ConflictError("原件没有可索引文本")
        ids = [uuid5(generation_id, str(index)) for index in range(len(chunks))]
        stage = "embedding"
        budget = DeepBudget(engine, actor_id, settings, Event(), deep=False)
        client = create_vector_client(settings)
        try:
            store = VectorStore(client, "zhiju_" + signature, dimensions)
            with EmbeddingClient(settings) as embedding:
                for start in range(0, len(chunks), 10):
                    _heartbeat(engine, settings, generation_id, token)
                    stage = "embedding"
                    batch = chunks[start : start + 10]
                    budget.reserve(
                        "index_embedding",
                        sum(len(chunk.text.encode("utf-8")) for chunk in batch),
                    )
                    # 额度竞争可能等待，外发前再次核对任务和管理员授权。
                    _heartbeat(engine, settings, generation_id, token)
                    vectors = embedding.embed_documents([chunk.text for chunk in batch])
                    _heartbeat(engine, settings, generation_id, token)
                    stage = "vector_write"
                    store.upsert(
                        generation_id,
                        ids[start : start + 10],
                        vectors,
                        texts=[chunk.text for chunk in batch],
                    )
            _heartbeat(engine, settings, generation_id, token)
            if store.count(generation_id) != len(chunks):
                raise VectorStoreError("代次向量数量不完整")
            if store.keyword_count(generation_id) != len(chunks):
                raise VectorStoreError("代次关键词数量不完整")
            stage = "publishing"
            with Session(engine) as session, session.begin():
                item, document = _task_context(session, generation_id)
                if (
                    item.status != "building"
                    or item.lease_token != token
                    or item.lease_until is None
                    or item.lease_until <= datetime.now(UTC)
                ):
                    raise ConflictError("任务租约已失效")
                session.execute(
                    delete(DocumentChunk).where(
                        DocumentChunk.generation_id == generation_id
                    )
                )
                for index, chunk in enumerate(chunks):
                    session.add(
                        DocumentChunk(
                            id=ids[index],
                            generation_id=generation_id,
                            ordinal=index,
                            text=chunk.text,
                            start_offset=chunk.start_offset,
                            end_offset=chunk.end_offset,
                            start_line=chunk.start_line,
                            end_line=chunk.end_line,
                            title_path=json.dumps(chunk.title_path, ensure_ascii=False),
                        )
                    )
                if document.current_generation_id:
                    old = session.get(IndexGeneration, document.current_generation_id)
                    if old:
                        old.status = "retired"
                document.current_generation_id = generation_id
                item.status, item.chunk_count, item.error_code = (
                    "published",
                    len(chunks),
                    None,
                )
                item.execution = {
                    "config_version": config_version(settings),
                    "model": settings.embedding_model,
                    "stage": "published",
                    "total_ms": round((time.monotonic() - started) * 1000),
                    "chunk_count": len(chunks),
                    "usage": None,
                    "cost": "unknown",
                }
                item.lease_until, item.lease_token = None, None
        finally:
            client.close()
    except (
        DeepBudgetExceeded,
        EmbeddingError,
        VectorStoreError,
        ConflictError,
        ForbiddenError,
        NotFoundError,
    ) as error:
        with Session(engine) as session, session.begin():
            failed_item = session.get(
                IndexGeneration, generation_id, with_for_update=True
            )
            if failed_item and (
                failed_item.lease_token == token
                or (not claimed and failed_item.status == "queued")
            ):
                failed_item.status, failed_item.error_code = (
                    "failed",
                    type(error).__name__,
                )
                failed_item.execution = {
                    "config_version": config_version(settings),
                    "model": settings.embedding_model,
                    "stage": stage,
                    "total_ms": round((time.monotonic() - started) * 1000),
                    "usage": None,
                    "cost": "unknown",
                }
                failed_item.lease_until, failed_item.lease_token = None, None
