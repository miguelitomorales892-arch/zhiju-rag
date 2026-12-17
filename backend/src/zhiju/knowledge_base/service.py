"""公共知识库管理；删除时先停止可见性，再清理申请原件。"""

from collections.abc import Mapping
from pathlib import Path
from uuid import UUID

from sqlalchemy import Engine, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from zhiju.auth.service import require_admin
from zhiju.core.errors import ConflictError, InvalidDocumentError, NotFoundError
from zhiju.db.models import Document, DocumentUpload, KnowledgeBase, User
from zhiju.file_rag.storage import source_path
from zhiju.knowledge_base.index_cleanup import hide_documents


def list_knowledge_bases(
    engine: Engine, actor: User, offset: int, limit: int
) -> list[KnowledgeBase]:
    """启用普通账号只读 active；管理员可查看尚未删除的全部库。"""
    with Session(engine) as session:
        query = select(KnowledgeBase).where(
            KnowledgeBase.status != "deleted"
            if actor.is_admin
            else KnowledgeBase.status == "active"
        )
        return list(
            session.scalars(
                query.order_by(KnowledgeBase.created_at, KnowledgeBase.id)
                .offset(offset)
                .limit(limit)
            )
        )


def get_knowledge_base(
    engine: Engine, actor: User, knowledge_base_id: UUID
) -> KnowledgeBase:
    """不可见与不存在统一返回未找到，避免泄露隐藏库信息。"""
    with Session(engine) as session:
        item = session.get(KnowledgeBase, knowledge_base_id)
        if (
            item is None
            or item.status == "deleted"
            or (not actor.is_admin and item.status != "active")
        ):
            raise NotFoundError("知识库不存在或不可访问")
        return item


def create_knowledge_base(
    engine: Engine,
    actor_id: UUID,
    name: str,
    description: str,
    project_tag: str | None,
    default_product_version: str | None,
) -> KnowledgeBase:
    """创建公共库；创建人用于追溯，不产生独占读取权限。"""
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            require_admin(session, actor_id)
            item = KnowledgeBase(
                name=name,
                description=description,
                project_tag=project_tag,
                default_product_version=default_product_version,
                created_by=actor_id,
            )
            session.add(item)
            session.flush()
        return item
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise ConflictError("知识库名称已被使用") from None
        raise


def update_knowledge_base(
    engine: Engine,
    actor_id: UUID,
    knowledge_base_id: UUID,
    changes: Mapping[str, str | None],
) -> KnowledgeBase:
    """编辑元数据或切换 active/archived，禁止客户端任意推进删除状态。"""
    try:
        with Session(engine, expire_on_commit=False) as session, session.begin():
            require_admin(session, actor_id)
            item = session.scalar(
                select(KnowledgeBase)
                .where(KnowledgeBase.id == knowledge_base_id)
                .with_for_update()
            )
            if item is None or item.status == "deleted":
                raise NotFoundError("知识库不存在")
            if item.status not in ("active", "archived"):
                raise ConflictError("知识库正在清理，不能编辑或恢复")
            for field, value in changes.items():
                if field not in {
                    "name",
                    "description",
                    "project_tag",
                    "default_product_version",
                    "status",
                }:
                    raise ValueError("不支持的知识库字段")
                if field == "status" and value not in ("active", "archived"):
                    raise ValueError("不支持的知识库状态")
                setattr(item, field, value)
            session.flush()
            # onupdate 时间由数据库求值；在会话关闭前取回，避免响应序列化懒加载。
            session.refresh(item)
        return item
    except IntegrityError as error:
        if getattr(error.orig, "sqlstate", None) == "23505":
            raise ConflictError("知识库名称已被使用") from None
        raise


def delete_knowledge_base(
    engine: Engine, actor_id: UUID, knowledge_base_id: UUID, data_root: Path
) -> None:
    """先隐藏并取消任务，再幂等清理文件；失败保留状态，允许再次删除。"""
    with Session(engine) as session, session.begin():
        require_admin(session, actor_id)
        item = session.scalar(
            select(KnowledgeBase)
            .where(KnowledgeBase.id == knowledge_base_id)
            .with_for_update()
        )
        if item is None:
            raise NotFoundError("知识库不存在")
        if item.status == "deleted":
            return
        # 允许重入 deleting：进程若在清理中退出，下一次请求可继续完成。
        item.status = "deleting"
        indexed = list(
            session.scalars(
                select(Document)
                .where(Document.knowledge_base_id == knowledge_base_id)
                .with_for_update()
            )
        )
        hide_documents(session, [doc for doc in indexed if doc.status != "deleted"])
        ids = list(
            session.scalars(
                select(DocumentUpload.id)
                .where(DocumentUpload.knowledge_base_id == knowledge_base_id)
                .with_for_update()
            )
        )
        session.execute(
            update(DocumentUpload)
            .where(DocumentUpload.knowledge_base_id == knowledge_base_id)
            .values(status="deleted", parsed_text=None, lease_until=None)
        )
    failed = False
    for upload_id in ids:
        try:
            source_path(data_root, upload_id).unlink(missing_ok=True)
        except OSError, InvalidDocumentError:
            failed = True
    with Session(engine) as session, session.begin():
        item = session.get(KnowledgeBase, knowledge_base_id, with_for_update=True)
        assert item is not None
        # 并发清理中已有请求成功完成时，不因另一请求的瞬时失败回退状态。
        if item.status != "deleted":
            has_indexes = session.scalar(
                select(Document.id).where(
                    Document.knowledge_base_id == knowledge_base_id,
                    Document.status != "deleted",
                )
            )
            item.status = (
                "delete_failed"
                if failed
                else ("deleting" if has_indexes else "deleted")
            )
        failed = item.status == "delete_failed"
    if failed:
        raise ConflictError("知识库已隐藏，但部分原件清理失败，请修复存储后再次删除")
