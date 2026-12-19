"""管理员显式索引，启用账号独立检索和读取当前来源。"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from threading import Lock
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from starlette.responses import PlainTextResponse

from zhiju.api.dependencies import AdminUser, CurrentUser, Database, RuntimeSettings
from zhiju.api.schemas.indexing import (
    DebugHit,
    DebugResponse,
    DocumentView,
    GenerationView,
    IndexRequest,
    RollbackRequest,
    SearchHit,
    SearchRequest,
    SearchResponse,
)
from zhiju.chat.context import (
    INTERLEAVED_DOCUMENT_ORDER,
    order_context_candidates,
    prepare_context,
)
from zhiju.core.errors import RateLimitError
from zhiju.file_rag.pdf_tables import PdfTable
from zhiju.knowledge_base import index_cleanup, index_lifecycle, indexing, retrieval

router = APIRouter(tags=["索引与检索"])

# 独立检索和诊断共用进程内名额，问答内部的检索仍由 ChatRuntime 限制。
_MAX_ACTIVE_SEARCHES = 5
_searching_users: set[UUID] = set()
_search_lock = Lock()


@contextmanager
def _search_slot(actor: UUID) -> Iterator[None]:
    """同步路由由线程池并发执行。锁只保护名额变更，实际工作退出后才归还。"""
    with _search_lock:
        if actor in _searching_users:
            raise RateLimitError("当前账号还有检索在进行，请稍后重试")
        if len(_searching_users) >= _MAX_ACTIVE_SEARCHES:
            raise RateLimitError("检索服务繁忙，请稍后重试")
        _searching_users.add(actor)
    try:
        yield
    finally:
        with _search_lock:
            _searching_users.remove(actor)


@router.post("/uploads/{upload_id}/index", status_code=202)
def request_index(
    upload_id: UUID,
    body: IndexRequest,
    admin: AdminUser,
    engine: Database,
    settings: RuntimeSettings,
) -> GenerationView:
    """显式批准发送该解析原件到所配置嵌入服务。"""
    return GenerationView.model_validate(
        indexing.request_index(
            engine,
            settings,
            admin.id,
            upload_id,
            body.document_id,
            product_version=body.product_version,
        )
    )


@router.get("/knowledge-bases/{knowledge_base_id}/index-generations")
def list_generations(
    knowledge_base_id: UUID, admin: AdminUser, engine: Database
) -> list[GenerationView]:
    return [
        GenerationView.model_validate(item)
        for item in indexing.list_generations(engine, admin.id, knowledge_base_id)
    ]


@router.get("/index-generations/{generation_id}")
def get_generation(
    generation_id: UUID, admin: AdminUser, engine: Database
) -> GenerationView:
    return GenerationView.model_validate(
        indexing.get_generation(engine, admin.id, generation_id)
    )


@router.post("/index-generations/{generation_id}/retry")
def retry_generation(
    generation_id: UUID, admin: AdminUser, engine: Database
) -> GenerationView:
    return GenerationView.model_validate(
        indexing.retry_generation(engine, admin.id, generation_id)
    )


@router.post("/index-generations/{generation_id}/cancel")
def cancel_generation(
    generation_id: UUID, admin: AdminUser, engine: Database
) -> GenerationView:
    return GenerationView.model_validate(
        indexing.cancel_generation(engine, admin.id, generation_id)
    )


@router.get("/knowledge-bases/{knowledge_base_id}/documents")
def list_documents(
    knowledge_base_id: UUID, user: CurrentUser, engine: Database
) -> list[DocumentView]:
    return [
        DocumentView.model_validate(item)
        for item in retrieval.list_documents(engine, user.id, knowledge_base_id)
    ]


@router.post("/index-generations/{generation_id}/rollback")
def rollback_generation(
    generation_id: UUID,
    body: RollbackRequest,
    admin: AdminUser,
    engine: Database,
    settings: RuntimeSettings,
) -> GenerationView:
    return GenerationView.model_validate(
        index_lifecycle.rollback_generation(
            engine,
            settings,
            admin.id,
            generation_id,
            body.expected_current_generation_id,
        )
    )


@router.post("/retrieval/search")
def search(
    body: SearchRequest, user: CurrentUser, engine: Database, settings: RuntimeSettings
) -> SearchResponse:
    with _search_slot(user.id):
        result = retrieval.search_detailed(
            engine,
            settings,
            user.id,
            body.query,
            body.knowledge_base_ids,
            body.top_k,
            options=body.options,
        )
        return SearchResponse(
            results=[SearchHit.model_validate(hit) for hit in result.results],
            mode=result.mode,
            request_id=result.request_id,
            elapsed_ms=result.timings["total_ms"],
            rerank_status=result.rerank_status,
        )


@router.post("/retrieval/debug")
def debug_search(
    body: SearchRequest, admin: AdminUser, engine: Database, settings: RuntimeSettings
) -> DebugResponse:
    """维护者查看当前授权结果的两路名次；不保存调试正文。"""
    with _search_slot(admin.id):
        result = retrieval.search_detailed(
            engine,
            settings,
            admin.id,
            body.query,
            body.knowledge_base_ids,
            max(body.top_k, settings.rerank_candidate_count),
            options=body.options,
            debug=True,
        )
        ordered = order_context_candidates(result, body.query)
        prepared = prepare_context(
            ordered.results,
            body.query,
            settings,
            pdf_neighbours=ordered.pdf_neighbours,
            pdf_tables=ordered.pdf_tables,
            candidate_order_strategy=INTERLEAVED_DOCUMENT_ORDER
            if ordered is not result
            else "retrieval_order",
        )
        return DebugResponse(
            results=[
                DebugHit.model_validate(hit) for hit in result.results[: body.top_k]
            ],
            mode=result.mode,
            request_id=result.request_id,
            timings=result.timings,
            candidates=[DebugHit.model_validate(hit) for hit in result.candidates],
            rerank_status=result.rerank_status,
            rerank_usage=result.rerank_usage,
            context=prepared.diagnostics,
            context_preview=[asdict(item) for item in prepared.citations],
        )


@router.get("/documents/{document_id}/source", response_class=PlainTextResponse)
def read_source(
    document_id: UUID, generation_id: UUID, user: CurrentUser, engine: Database
) -> PlainTextResponse:
    content, state, metadata = retrieval.read_source_snapshot(
        engine, user.id, document_id, generation_id
    )
    return PlainTextResponse(
        content,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Source-State": state,
            **metadata,
        },
    )


@router.get("/documents/{document_id}/source/tables")
def read_source_tables(
    document_id: UUID,
    generation_id: UUID,
    user: CurrentUser,
    engine: Database,
    response: Response,
    start_offset: Annotated[int, Query(ge=0)] = 0,
    end_offset: Annotated[int | None, Query(ge=0)] = None,
) -> list[PdfTable]:
    """读取指定来源的 PDF 表格结构，可用引用的起止偏移筛选，结束位置不包含在内。"""
    if end_offset is not None and end_offset <= start_offset:
        raise HTTPException(status_code=422, detail="结束偏移必须大于起始偏移")
    tables, state = retrieval.read_source_tables(
        engine,
        user.id,
        document_id,
        generation_id,
        start_offset=start_offset,
        end_offset=end_offset,
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Source-State"] = state
    return tables


@router.delete("/documents/{document_id}", status_code=202)
def delete_document(document_id: UUID, admin: AdminUser, engine: Database) -> Response:
    index_cleanup.delete_document(engine, admin.id, document_id)
    return Response(status_code=202)
