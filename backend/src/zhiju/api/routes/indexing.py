"""管理员显式索引，启用账号独立检索和读取当前来源。"""

from dataclasses import asdict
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
from zhiju.file_rag.pdf_tables import PdfTable
from zhiju.knowledge_base import index_cleanup, index_lifecycle, indexing, retrieval

router = APIRouter(tags=["索引与检索"])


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
        results=[DebugHit.model_validate(hit) for hit in result.results[: body.top_k]],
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
