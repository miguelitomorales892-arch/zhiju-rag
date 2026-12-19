"""申请状态与逐文件结果，不在普通状态接口返回原文。"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from zhiju.api.schemas.indexing import IndexRequest


class UploadView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    knowledge_base_id: UUID
    uploaded_by: UUID
    reviewed_by: UUID | None
    source_url: str | None = None
    final_url: str | None = None
    fetched_at: datetime | None = None
    source_version: str | None = None
    source_title: str | None = None
    content_hash: str
    processing_version: int = 1
    parse_mode: str = "auto"
    original_name: str
    byte_size: int
    status: str
    auto_index_pending: bool = False
    index_status: str | None = None
    error_code: str | None
    parse_report: dict[str, object] | None = None
    quality_reviewed_by: UUID | None = None
    quality_reviewed_at: datetime | None = None
    attempts: int
    created_at: datetime
    updated_at: datetime

    @field_serializer("parse_report")
    def report_summary(
        self, report: dict[str, object] | None
    ) -> dict[str, object] | None:
        """大表网格按来源代次读取，避免上传列表反复传输所有单元格。"""
        if report is None or "tables" not in report:
            return report
        return {key: value for key, value in report.items() if key != "tables"}


class UploadResult(BaseModel):
    filename: str
    upload: UploadView | None = None
    error: str | None = None


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approve", "reject"]


class UploadReviewRequest(IndexRequest):
    """批准时可指定更新的文档和产品版本，默认创建新文档。"""

    decision: Literal["approve", "reject"]


class ReparseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["auto", "force"] = "auto"


class UrlPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(min_length=1, max_length=2048)
    product_version: str | None = Field(default=None, min_length=1, max_length=100)


class UrlPreviewResult(BaseModel):
    upload: UploadView
    unchanged: bool
