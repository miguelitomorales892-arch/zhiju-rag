"""列出普通用户可以明确选入比较或摘要的文档代次。"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from zhiju.api.dependencies import CurrentUser, Database
from zhiju.chat.scoped import ComparisonSource, list_comparison_sources

router = APIRouter(tags=["问答"])


@router.get("/knowledge-bases/{knowledge_base_id}/comparison-sources")
def comparison_sources(
    knowledge_base_id: UUID,
    user: CurrentUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
) -> list[ComparisonSource]:
    """分页返回已发布或保留的历史代次，排除归档库和失效原件。"""
    return list_comparison_sources(engine, user.id, knowledge_base_id, offset, limit)
