"""公共知识库读取与管理员维护入口。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from zhiju.api.dependencies import AdminUser, AppSettings, CurrentUser, Database
from zhiju.api.schemas.knowledge_bases import (
    KnowledgeBaseCreate,
    KnowledgeBaseStats,
    KnowledgeBaseUpdate,
    KnowledgeBaseView,
)
from zhiju.knowledge_base import service

router = APIRouter(prefix="/knowledge-bases", tags=["公共知识库"])


@router.get("")
def list_knowledge_bases(
    user: CurrentUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[KnowledgeBaseView]:
    """普通账号只看到开放库，管理员可以看到归档库。"""
    return [
        KnowledgeBaseView.model_validate(item)
        for item in service.list_knowledge_bases(engine, user, offset, limit)
    ]


@router.get("/{knowledge_base_id}")
def get_knowledge_base(
    knowledge_base_id: UUID, user: CurrentUser, engine: Database
) -> KnowledgeBaseView:
    """按身份返回可见库，隐藏库不会因猜测 ID 而泄露。"""
    return KnowledgeBaseView.model_validate(
        service.get_knowledge_base(engine, user, knowledge_base_id)
    )


@router.get("/{knowledge_base_id}/stats")
def get_knowledge_base_stats(
    knowledge_base_id: UUID, user: CurrentUser, engine: Database
) -> KnowledgeBaseStats:
    """按整库统计，普通成员仅查看自己上传的任务进度。"""
    return KnowledgeBaseStats.model_validate(
        service.get_knowledge_base_stats(engine, user, knowledge_base_id)
    )


@router.post("", status_code=201)
def create_knowledge_base(
    body: KnowledgeBaseCreate, admin: AdminUser, engine: Database
) -> KnowledgeBaseView:
    """创建人只作追溯，所有启用账号共享开放库。"""
    return KnowledgeBaseView.model_validate(
        service.create_knowledge_base(
            engine,
            admin.id,
            body.name,
            body.description,
            body.project_tag,
            body.default_product_version,
        )
    )


@router.patch("/{knowledge_base_id}")
def update_knowledge_base(
    knowledge_base_id: UUID,
    body: KnowledgeBaseUpdate,
    admin: AdminUser,
    engine: Database,
) -> KnowledgeBaseView:
    """编辑元数据，归档或恢复开放。"""
    changes: dict[str, str | None] = body.model_dump(exclude_unset=True)
    return KnowledgeBaseView.model_validate(
        service.update_knowledge_base(engine, admin.id, knowledge_base_id, changes)
    )


@router.delete("/{knowledge_base_id}", status_code=204)
def delete_knowledge_base(
    knowledge_base_id: UUID, admin: AdminUser, engine: Database, settings: AppSettings
) -> Response:
    """隐藏知识库并清理原件；清理失败可重复请求。"""
    service.delete_knowledge_base(
        engine, admin.id, knowledge_base_id, settings.data_root
    )
    return Response(status_code=204)
