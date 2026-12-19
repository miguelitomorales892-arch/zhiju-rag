"""上传申请、审核与可取消的文本解析；不把 parsed 当作已可检索。"""

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import BinaryIO, Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine, func, or_, select
from sqlalchemy.orm import Session, with_expression

from zhiju.core.errors import (
    ConflictError,
    ForbiddenError,
    InvalidDocumentError,
    NotFoundError,
)
from zhiju.db.audit import record_admin_action
from zhiju.db.models import (
    Document,
    DocumentUpload,
    IndexGeneration,
    KnowledgeBase,
    User,
)
from zhiju.file_rag.ocr import OcrOptions, ParsedDocument
from zhiju.file_rag.parsing import parse_document
from zhiju.file_rag.storage import read_text, save_upload, source_path


def _lock_context(
    session: Session, actor_id: UUID, knowledge_base_id: UUID, admin: bool = False
) -> tuple[User, KnowledgeBase]:
    """写入按账号、知识库顺序加锁，复查撤权与归档。"""
    actor = session.scalar(
        select(User).where(User.id == actor_id).with_for_update(read=True)
    )
    if actor is None or not actor.is_active or (admin and not actor.is_admin):
        raise ForbiddenError("账号不可用或没有维护权限")
    kb = session.scalar(
        select(KnowledgeBase)
        .where(KnowledgeBase.id == knowledge_base_id)
        .with_for_update()
    )
    if kb is None or kb.status != "active":
        raise ConflictError("知识库未开放，不能上传或处理申请")
    return actor, kb


def submit_upload(
    engine: Engine,
    root: Path,
    actor_id: UUID,
    knowledge_base_id: UUID,
    filename: str,
    stream: BinaryIO,
    max_bytes: int,
) -> DocumentUpload:
    """保存不可变原件；同一申请人的重复内容返回原记录，其他重复不泄漏 ID。"""
    upload_id = uuid4()
    with Session(engine) as session, session.begin():
        _lock_context(session, actor_id, knowledge_base_id)
    digest, size = save_upload(root, upload_id, filename, stream, max_bytes)
    committed = False
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            _lock_context(session, actor_id, knowledge_base_id)
            existing = session.scalar(
                select(DocumentUpload).where(
                    DocumentUpload.knowledge_base_id == knowledge_base_id,
                    DocumentUpload.content_hash == digest,
                    DocumentUpload.status.not_in(("rejected", "cancelled", "deleted")),
                )
            )
            if existing is not None:
                if existing.uploaded_by != actor_id:
                    raise ConflictError("该知识库已有相同内容或正在处理相同内容")
                return existing
            item = DocumentUpload(
                id=upload_id,
                knowledge_base_id=knowledge_base_id,
                uploaded_by=actor_id,
                original_name=filename,
                content_hash=digest,
                byte_size=size,
            )
            session.add(item)
            session.flush()
            # 开始提交后若连接中断，结果可能不确定；宁可保留孤立原件也不误删已提交资料。
            committed = True
        return item
    finally:
        if not committed:
            source_path(root, upload_id).unlink(missing_ok=True)


# 上传人只能看到自己申请的进度，无需开放管理员的索引任务列表。
_INDEX_STATUS = with_expression(
    DocumentUpload.index_status,
    select(IndexGeneration.status)
    .where(IndexGeneration.upload_id == DocumentUpload.id)
    .order_by(IndexGeneration.created_at.desc())
    .limit(1)
    .scalar_subquery(),
)


def _visible_upload(session: Session, actor: User, upload_id: UUID) -> DocumentUpload:
    """申请资料仅管理员和申请人可见，不因属于公共库而公开待审内容。"""
    item = session.get(DocumentUpload, upload_id, options=[_INDEX_STATUS])
    kb = session.get(KnowledgeBase, item.knowledge_base_id) if item else None
    if (
        item is None
        or item.status == "deleted"
        or kb is None
        or kb.status == "deleted"
        or (
            not actor.is_admin
            and (item.uploaded_by != actor.id or kb.status != "active")
        )
    ):
        raise NotFoundError("申请不存在或不可访问")
    return item


def get_upload(
    engine: Engine, actor: User, upload_id: UUID, include_text: bool = False
) -> DocumentUpload:
    """返回授权可见的申请状态，HTTP 响应模型不自动包含原文。"""
    with Session(engine) as session:
        item = _visible_upload(session, actor, upload_id)
        if include_text:
            session.refresh(item, attribute_names=["parsed_text"])
        return item


def list_uploads(
    engine: Engine, actor: User, knowledge_base_id: UUID, offset: int, limit: int
) -> list[DocumentUpload]:
    """分页列出申请；普通账号仅看到自己提交的记录。"""
    with Session(engine) as session:
        kb = session.get(KnowledgeBase, knowledge_base_id)
        if (
            kb is None
            or kb.status == "deleted"
            or (not actor.is_admin and kb.status != "active")
        ):
            raise NotFoundError("知识库不存在或不可访问")
        query = (
            select(DocumentUpload)
            .options(_INDEX_STATUS)
            .where(
                DocumentUpload.knowledge_base_id == knowledge_base_id,
                DocumentUpload.status != "deleted",
            )
        )
        if not actor.is_admin:
            query = query.where(DocumentUpload.uploaded_by == actor.id)
        return list(
            session.scalars(
                query.order_by(DocumentUpload.created_at, DocumentUpload.id)
                .offset(offset)
                .limit(limit)
            )
        )


def review_upload(
    engine: Engine,
    actor_id: UUID,
    upload_id: UUID,
    decision: Literal["approve", "reject"],
    *,
    document_id: UUID | None = None,
    product_version: str | None = None,
) -> DocumentUpload:
    """审批绑定不可变原件，重复批准不会重复推进任务。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        item = session.get(DocumentUpload, upload_id)
        if item is None:
            raise NotFoundError("申请不存在")
        _lock_context(session, actor_id, item.knowledge_base_id, admin=True)
        session.refresh(item, with_for_update=True)
        if (
            decision == "approve"
            and item.reviewed_by is not None
            and item.status
            in ("queued", "processing", "needs_review", "parsed", "failed")
        ):
            return item
        if decision == "reject" and item.status == "rejected":
            return item
        if item.status != "pending":
            raise ConflictError("当前申请状态不允许审核")
        if decision == "approve":
            if document_id is not None:
                target = session.get(Document, document_id)
                if (
                    target is None
                    or target.knowledge_base_id != item.knowledge_base_id
                    or target.status != "active"
                ):
                    raise NotFoundError("文档不存在或不可更新")
            item.index_request = {
                "document_id": str(document_id) if document_id else None,
                "product_version": product_version,
            }
        item.status = "queued" if decision == "approve" else "rejected"
        item.reviewed_by = actor_id
        item.reviewed_at = datetime.now(UTC)
        record_admin_action(
            session,
            actor_id,
            "批准上传" if decision == "approve" else "驳回上传",
            "上传申请",
            item.id,
        )
        item.next_dispatch_at = datetime.now(UTC)
        session.flush()
        session.refresh(item)
    return item


def change_upload(
    engine: Engine, actor: User, upload_id: UUID, action: Literal["cancel", "retry"]
) -> DocumentUpload:
    """申请人或管理员取消/重试；重试仅复用已经审核的不可变内容。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        item = _visible_upload(session, actor, upload_id)
        current_actor, _ = _lock_context(session, actor.id, item.knowledge_base_id)
        if not current_actor.is_admin and item.uploaded_by != current_actor.id:
            raise NotFoundError("申请不存在或不可访问")
        session.refresh(item, with_for_update=True)
        if action == "cancel":
            if item.status == "cancelled":
                return item
            if item.status not in (
                "pending",
                "queued",
                "processing",
                "needs_review",
                "url_preview",
                "failed",
            ):
                raise ConflictError("当前状态不能取消")
            item.status = "cancelled"
            item.index_request = None
        else:
            if item.status != "failed" or item.reviewed_by is None:
                raise ConflictError("仅已批准且失败的任务可以重试")
            item.status, item.attempts = "queued", 0
            item.next_dispatch_at = datetime.now(UTC)
        item.lease_until = None
        item.lease_token = None
        item.error_code = None
        if current_actor.is_admin:
            record_admin_action(
                session,
                actor.id,
                "取消处理" if action == "cancel" else "重试解析",
                "上传申请",
                item.id,
            )
        session.flush()
        session.refresh(item)
    return item


def pending_dispatches(engine: Engine) -> list[UUID]:
    """数据库作为持久排队记录；租约过期最多自动重试三次。"""
    now = datetime.now(UTC)
    with Session(engine) as session, session.begin():
        records = list(
            session.scalars(
                select(DocumentUpload)
                .where(
                    or_(
                        (DocumentUpload.status == "queued")
                        & (DocumentUpload.next_dispatch_at <= now),
                        (DocumentUpload.status == "processing")
                        & (DocumentUpload.lease_until <= now),
                    )
                )
                .order_by(DocumentUpload.created_at)
                .limit(50)
                .with_for_update(skip_locked=True)
            )
        )
        ids: list[UUID] = []
        for item in records:
            item.lease_token = None
            if item.attempts >= 3:
                item.status, item.error_code = "failed", "worker_interrupted"
                item.lease_until = None
                continue
            item.status = "queued"
            item.lease_until = None
            item.next_dispatch_at = now + timedelta(seconds=30)
            ids.append(item.id)
        return ids


def process_upload(
    engine: Engine,
    root: Path,
    upload_id: UUID,
    max_bytes: int,
    ocr_options: OcrOptions | None = None,
) -> None:
    """短事务领取租约，事务外读取原件，最后复核状态后发布解析结果。"""
    with Session(engine) as session, session.begin():
        item = session.get(DocumentUpload, upload_id)
        if item is None:
            return
        uploader = session.scalar(
            select(User).where(User.id == item.uploaded_by).with_for_update(read=True)
        )
        kb = session.scalar(
            select(KnowledgeBase)
            .where(KnowledgeBase.id == item.knowledge_base_id)
            .with_for_update()
        )
        session.refresh(item, with_for_update=True)
        if item.status != "queued" or item.reviewed_by is None:
            return
        if (
            kb is None
            or kb.status != "active"
            or uploader is None
            or not uploader.is_active
        ):
            item.status, item.error_code = "failed", "access_unavailable"
            return
        item.status = "processing"
        item.attempts += 1
        token = uuid4()
        item.lease_token = token
        item.lease_until = datetime.now(UTC) + timedelta(
            seconds=360 if ocr_options and ocr_options.enabled else 120
        )
        expected_hash = item.content_hash
        filename = item.original_name
        if item.parse_mode == "force":
            ocr_options = (ocr_options or OcrOptions()).model_copy(
                update={"force": True}
            )
        kb_id = item.knowledge_base_id
        uploader_id = item.uploaded_by
    started = time.monotonic()
    parsed: ParsedDocument | None = None
    content: str | None = None
    error: str | None = None
    try:
        if filename.lower().endswith((".txt", ".md", ".markdown")):
            content = read_text(root, upload_id, expected_hash, max_bytes)
        else:
            parsed = parse_document(
                root, upload_id, expected_hash, max_bytes, filename, ocr_options
            )
            content = parsed.text
    except InvalidDocumentError as cause:
        error = (
            "source_unavailable_or_changed"
            if filename.lower().endswith((".txt", ".md", ".markdown"))
            else str(cause)[:64]
        )
    except OSError, UnicodeError:
        error = "source_unavailable_or_changed"
    with Session(engine) as session, session.begin():
        uploader = session.scalar(
            select(User).where(User.id == uploader_id).with_for_update(read=True)
        )
        kb = session.scalar(
            select(KnowledgeBase).where(KnowledgeBase.id == kb_id).with_for_update()
        )
        item = session.get(DocumentUpload, upload_id, with_for_update=True)
        if (
            item is None
            or item.status != "processing"
            or item.lease_token != token
            or item.lease_until is None
            or item.lease_until <= datetime.now(UTC)
        ):
            return
        if (
            kb is None
            or kb.status != "active"
            or uploader is None
            or not uploader.is_active
        ):
            error = "access_unavailable"
        item.status = (
            "failed"
            if error
            else ("needs_review" if parsed and parsed.needs_review else "parsed")
        )
        item.execution = {
            "stage": "parsing",
            "total_ms": round((time.monotonic() - started) * 1000),
            "parser_version": parsed.parser_version
            if parsed
            else (
                "text-v1"
                if filename.lower().endswith((".txt", ".md", ".markdown"))
                else None
            ),
            "usage": None,
            "cost": "unknown",
            "attempt": item.attempts,
        }
        item.parse_report = (
            None
            if error or parsed is None
            else {
                "parser_version": parsed.parser_version,
                "options": (ocr_options or OcrOptions()).model_dump(
                    mode="json", exclude={"model_dir"}
                ),
                "pages": [page.model_dump(exclude={"text"}) for page in parsed.pages],
                **(
                    {"tables": [table.model_dump() for table in parsed.tables]}
                    if parsed.tables
                    else {}
                ),
            }
        )
        item.quality_reviewed_by = None
        item.quality_reviewed_at = None
        item.error_code = error
        item.parsed_text = None if error else content
        item.lease_until = None
        item.lease_token = None


def review_quality(
    engine: Engine,
    actor_id: UUID,
    upload_id: UUID,
    decision: Literal["approve", "reject"],
) -> DocumentUpload:
    """质量复核绑定不可变解析结果，独立于上传业务审批。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        item = session.get(DocumentUpload, upload_id)
        if item is None:
            raise NotFoundError("申请不存在")
        _lock_context(session, actor_id, item.knowledge_base_id, admin=True)
        session.refresh(item, with_for_update=True)
        target = "parsed" if decision == "approve" else "cancelled"
        if item.status == target and item.quality_reviewed_by is not None:
            return item
        if item.status != "needs_review":
            raise ConflictError("仅待复核结果可以确认或取消")
        item.status = target
        if decision == "reject":
            item.index_request = None
        item.quality_reviewed_by = actor_id
        item.quality_reviewed_at = datetime.now(UTC)
        record_admin_action(
            session,
            actor_id,
            "复核通过" if decision == "approve" else "复核驳回",
            "上传申请",
            item.id,
        )
        session.flush()
        session.refresh(item)
    return item


def reparse_upload(
    engine: Engine,
    root: Path,
    actor_id: UUID,
    upload_id: UUID,
    max_bytes: int,
    mode: Literal["auto", "force"],
) -> DocumentUpload:
    """复制原件建立新的处理版本；旧解析及已发布引用保持不变。"""
    import hashlib
    from io import BytesIO

    new_id = uuid4()
    with Session(engine, expire_on_commit=False) as session, session.begin():
        source = session.get(DocumentUpload, upload_id)
        if source is None:
            raise NotFoundError("申请不存在")
        _lock_context(session, actor_id, source.knowledge_base_id, admin=True)
        session.refresh(source, with_for_update=True)
        if (
            source.status not in ("parsed", "needs_review", "failed")
            or source.reviewed_by is None
            or not source.original_name.lower().endswith(".pdf")
        ):
            raise ConflictError("仅已批准的 PDF 处理结果可建立新解析版本")
        with source_path(root, source.id).open("rb") as stream:
            content = stream.read(max_bytes + 1)
        if (
            len(content) > max_bytes
            or hashlib.sha256(content).hexdigest() != source.content_hash
        ):
            raise ConflictError("原件内容已改变或超过限制")
        version = (
            session.scalar(
                select(func.max(DocumentUpload.processing_version)).where(
                    DocumentUpload.knowledge_base_id == source.knowledge_base_id,
                    DocumentUpload.content_hash == source.content_hash,
                )
            )
            or 1
        )
        digest, size = save_upload(
            root, new_id, source.original_name, BytesIO(content), max_bytes
        )
        # 提交结果不确定时保留复制原件，避免误删已提交记录所指文件。
        item = DocumentUpload(
            id=new_id,
            knowledge_base_id=source.knowledge_base_id,
            uploaded_by=source.uploaded_by,
            reviewed_by=actor_id,
            reviewed_at=datetime.now(UTC),
            original_name=source.original_name,
            content_hash=digest,
            byte_size=size,
            processing_version=version + 1,
            parse_mode=mode,
            status="queued",
        )
        session.add(item)
        record_admin_action(session, actor_id, "重新解析", "上传申请", new_id)
        session.flush()
        session.refresh(item)
    return item
