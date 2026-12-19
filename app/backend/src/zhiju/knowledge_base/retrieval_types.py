"""检索选项在独立查询和问答中共享，未知值在入口明确拒绝。"""

from dataclasses import dataclass, field
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from zhiju.file_rag.pdf_tables import PdfTable

SearchMode = Literal["vector", "keyword", "hybrid"]


class SearchOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: SearchMode | None = None
    rerank: bool | None = None
    expand_context: bool | None = None
    project_tag: str | None = Field(default=None, min_length=1, max_length=100)
    product_version: str | None = Field(default=None, min_length=1, max_length=100)
    unknown_version: bool = False
    document_types: list[Literal["txt", "markdown", "pdf", "docx", "html"]] = Field(
        default_factory=list, max_length=5
    )
    document_status: Literal["active"] = "active"

    @field_validator("project_tag", "product_version")
    @classmethod
    def trim_filter(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("筛选条件不能为空白")
        return value.strip() if value is not None else None

    @model_validator(mode="after")
    def check_version(self) -> Self:
        if self.product_version is not None and self.unknown_version:
            raise ValueError("指定版本与未知版本不能同时选择")
        return self


@dataclass(frozen=True)
class SearchHit:
    """经过业务授权复核的检索结果。"""

    chunk_id: UUID
    document_id: UUID
    generation_id: UUID
    upload_id: UUID
    knowledge_base_id: UUID
    filename: str
    text: str
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    title_path: list[str]
    score: float
    score_kind: str = "cosine"
    product_version: str | None = None
    document_type: str | None = None
    vector_rank: int | None = None
    vector_score: float | None = None
    keyword_rank: int | None = None
    keyword_score: float | None = None
    retrieval_rank: int | None = None
    rerank_rank: int | None = None
    rerank_score: float | None = None
    expanded: bool = False


@dataclass(frozen=True)
class SearchResult:
    results: list[SearchHit]
    mode: SearchMode
    request_id: str
    timings: dict[str, int]
    candidates: list[SearchHit] = field(default_factory=list)
    rerank_status: str = "disabled"
    rerank_usage: dict[str, int] | None = None
    pdf_neighbours: list[SearchHit] = field(default_factory=list)
    pdf_tables: dict[UUID, list[PdfTable]] = field(default_factory=dict)


class DeepBudgetExceeded(Exception):
    """付费操作预留被拒；已有并复核过权限的本次检索结果可继续展示。"""

    def __init__(self, reason: str, partial: SearchResult | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.partial = partial

    @property
    def user_message(self) -> str:
        if self.reason == "daily_budget":
            return "今日模型预算不足，请联系管理员或在次日 UTC 00:00 后重试"
        return "本次请求超出模型预算，请缩小范围或拆分问题"
