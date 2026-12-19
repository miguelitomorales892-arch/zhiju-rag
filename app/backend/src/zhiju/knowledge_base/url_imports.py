"""管理员网页预览和不可变快照，抓取失败不会修改已发布版本。"""

import hashlib
from datetime import UTC, datetime
from io import BytesIO
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from zhiju.core.errors import ConflictError, NotFoundError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import DocumentUpload
from zhiju.file_rag.storage import save_upload, source_path
from zhiju.file_rag.url_fetch import FetchOptions, fetch_isolated, normalize_url
from zhiju.knowledge_base.documents import _lock_context
from zhiju.settings import Settings


def preview_url(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    kb_id: UUID,
    url: str,
    product_version: str | None = None,
) -> tuple[DocumentUpload, bool]:
    """抓取前后复查维护权限；只将已取回的确定内容写入待确认快照。"""
    with Session(engine) as session, session.begin():
        _lock_context(session, actor_id, kb_id, admin=True)
    canonical = normalize_url(url, settings.url_allowed_hosts)
    options = FetchOptions(
        allowed_hosts=settings.url_allowed_hosts,
        max_bytes=min(settings.url_max_bytes, settings.upload_max_bytes),
        timeout_seconds=settings.url_timeout_seconds,
        max_redirects=settings.url_max_redirects,
    )
    fetched = fetch_isolated(canonical, options)
    content = fetched.html.encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    uid = uuid4()
    filename = "web-" + hashlib.sha256(canonical.encode()).hexdigest()[:16] + ".html"
    committed = False
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            _lock_context(session, actor_id, kb_id, admin=True)
            existing = session.scalar(
                select(DocumentUpload)
                .where(
                    DocumentUpload.knowledge_base_id == kb_id,
                    DocumentUpload.source_url == canonical,
                    DocumentUpload.status.in_(("url_preview", "parsed")),
                )
                .order_by(DocumentUpload.created_at.desc())
            )
            if existing is not None and existing.content_hash == digest:
                return existing, True
            version = (
                session.scalar(
                    select(func.max(DocumentUpload.processing_version)).where(
                        DocumentUpload.knowledge_base_id == kb_id,
                        DocumentUpload.content_hash == digest,
                    )
                )
                or 0
            )
            save_upload(
                settings.data_root,
                uid,
                filename,
                BytesIO(content),
                settings.upload_max_bytes,
            )
            item = DocumentUpload(
                id=uid,
                created_at=datetime.now(UTC),
                knowledge_base_id=kb_id,
                uploaded_by=actor_id,
                original_name=filename,
                content_hash=digest,
                byte_size=len(content),
                processing_version=version + 1,
                status="url_preview",
                parsed_text=fetched.text,
                source_url=canonical,
                final_url=fetched.final_url,
                fetched_at=fetched.fetched_at,
                source_title=fetched.title,
                source_version=product_version or fetched.version,
            )
            session.add(item)
            session.flush()
            session.refresh(item)
            committed = True
        return item, False
    finally:
        if not committed:
            source_path(settings.data_root, uid).unlink(missing_ok=True)


def confirm_url(
    engine: Engine,
    actor_id: UUID,
    upload_id: UUID,
    decision: Literal["approve", "reject"],
) -> DocumentUpload:
    """确认绑定预览记录，不重新抓取网页或改变内容哈希。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        item = session.get(DocumentUpload, upload_id)
        if item is None or item.source_url is None:
            raise NotFoundError("网页预览不存在")
        _lock_context(session, actor_id, item.knowledge_base_id, admin=True)
        session.refresh(item, with_for_update=True)
        target = "parsed" if decision == "approve" else "cancelled"
        if item.status == target and item.reviewed_by is not None:
            return item
        if item.status != "url_preview":
            raise ConflictError("当前状态不能确认网页快照")
        item.status = target
        item.reviewed_by = actor_id
        item.reviewed_at = datetime.now(UTC)
        record_admin_action(
            session,
            actor_id,
            "确认网页" if decision == "approve" else "取消网页",
            "网页快照",
            item.id,
        )
        session.flush()
        session.refresh(item)
        return item


def refresh_url(
    engine: Engine, settings: Settings, actor_id: UUID, upload_id: UUID
) -> tuple[DocumentUpload, bool]:
    """从持久来源重新取回页面，失败保留原快照及索引指针。"""
    with Session(engine) as session, session.begin():
        item = session.get(DocumentUpload, upload_id)
        if item is None or item.source_url is None:
            raise NotFoundError("网页快照不存在")
        _lock_context(session, actor_id, item.knowledge_base_id, admin=True)
        if item.status not in ("parsed", "url_preview"):
            raise ConflictError("当前网页快照不能刷新")
        kb_id, url = item.knowledge_base_id, item.source_url
    return preview_url(engine, settings, actor_id, kb_id, url)
