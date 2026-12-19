"""知识库请求约束与对外响应。"""

from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Name = Annotated[str, Field(min_length=1, max_length=100)]
Tag = Annotated[str, Field(max_length=100)]


class KnowledgeBaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    description: str = Field(default="", max_length=4000)
    project_tag: Tag | None = None
    default_product_version: Tag | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """保留名称原值，拒绝空白名称和首尾空白。"""
        if not value.strip() or value != value.strip() or not value.isprintable():
            raise ValueError("名称不能含控制字符或首尾空白")
        return value


class KnowledgeBaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | None = None
    description: str | None = Field(default=None, max_length=4000)
    project_tag: Tag | None = None
    default_product_version: Tag | None = None
    status: Literal["active", "archived"] | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        """省略不修改，可空标签允许显式清除。"""
        if not self.model_fields_set:
            raise ValueError("至少提供一个修改字段")
        for field in ("name", "description", "status"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError("名称、描述和状态不能为 null")
        if self.name is not None:
            KnowledgeBaseCreate.validate_name(self.name)
        return self


class KnowledgeBaseStats(BaseModel):
    """当前账号在该库可见的逻辑文档和后台任务总数。"""

    document_count: int
    searchable_count: int
    processing_count: int
    failed_count: int


class KnowledgeBaseView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str
    project_tag: str | None
    default_product_version: str | None
    status: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime
