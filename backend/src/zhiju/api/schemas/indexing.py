"""索引任务与公开检索的数据契约。"""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

from zhiju.file_rag.lexical import LEXICAL_VERSION
from zhiju.knowledge_base.retrieval_types import SearchMode, SearchOptions


class IndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: UUID | None = None
    product_version: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("product_version")
    @classmethod
    def trim_version(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("版本不能为空白")
        return value.strip() if value is not None else None


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_current_generation_id: UUID


class GenerationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    document_id: UUID
    upload_id: UUID
    status: str
    error_code: str | None
    attempts: int
    chunk_count: int
    space_signature: str
    created_at: datetime
    product_version: str | None
    document_type: str | None
    lexical_version: str | None

    @computed_field
    def requires_lexical_rebuild(self) -> bool:
        """由服务端判断兼容性，页面无需复制当前词法版本常量。"""
        return self.lexical_version != LEXICAL_VERSION


class DocumentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    knowledge_base_id: UUID
    name: str
    status: str
    current_generation_id: UUID | None


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=4096)
    knowledge_base_ids: list[UUID] = Field(min_length=1, max_length=100)
    top_k: int = Field(default=5, ge=1, le=50)
    options: SearchOptions = Field(default_factory=SearchOptions)

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("查询不能为空白")
        return value


class SearchHit(BaseModel):
    model_config = ConfigDict(from_attributes=True)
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
    score_kind: str
    product_version: str | None
    document_type: str | None


class SearchResponse(BaseModel):
    results: list[SearchHit]
    mode: SearchMode
    request_id: str
    elapsed_ms: int
    rerank_status: str = "disabled"


class DebugHit(SearchHit):
    vector_rank: int | None
    vector_score: float | None
    keyword_rank: int | None
    keyword_score: float | None
    retrieval_rank: int | None
    rerank_rank: int | None
    rerank_score: float | None
    expanded: bool


class DebugResponse(BaseModel):
    results: list[DebugHit]
    candidates: list[DebugHit]
    rerank_status: str
    rerank_usage: dict[str, int] | None
    context: dict[str, object]
    context_preview: list[dict[str, object]]
    mode: SearchMode
    request_id: str
    timings: dict[str, int]
    fusion: str = "rrf-k60-equal-v1"
