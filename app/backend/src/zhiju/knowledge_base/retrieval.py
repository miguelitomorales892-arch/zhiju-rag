"""公开检索与来源：外部查询前后均以数据库状态为准。"""

import json
import logging
import re
import time
from bisect import bisect_right
from collections.abc import Callable, Sequence
from dataclasses import replace
from threading import Event
from typing import cast
from uuid import UUID, uuid4

from pydantic import TypeAdapter
from sqlalchemy import Engine, or_, select, tuple_
from sqlalchemy.orm import Session, load_only

from zhiju.auth.service import require_admin
from zhiju.chat.budget import DeepBudget
from zhiju.core.errors import ConflictError, ForbiddenError, NotFoundError
from zhiju.db.models import (
    Document,
    DocumentChunk,
    DocumentUpload,
    IndexGeneration,
    KnowledgeBase,
    User,
)
from zhiju.file_rag.fusion import RankedHit, fuse_ranks
from zhiju.file_rag.lexical import LEXICAL_VERSION
from zhiju.file_rag.pdf_tables import PdfTable
from zhiju.file_rag.vector_store import VectorHit, VectorStore, create_vector_client
from zhiju.knowledge_base.indexing import space_signature
from zhiju.knowledge_base.retrieval_types import (
    DeepBudgetExceeded,
    SearchOptions,
    SearchResult,
)
from zhiju.knowledge_base.retrieval_types import SearchHit as SearchHit
from zhiju.model_gateway.embeddings import EmbeddingClient
from zhiju.model_gateway.rerank import RerankClient, RerankError
from zhiju.settings import Settings

logger = logging.getLogger("zhiju.retrieval")


def _active_actor(session: Session, actor_id: UUID) -> User:
    actor = session.scalar(
        select(User).where(User.id == actor_id).with_for_update(read=True)
    )
    if actor is None or not actor.is_active:
        raise ForbiddenError("账号不可用")
    return actor


def _visible_documents(
    session: Session,
    actor_id: UUID,
    knowledge_base_ids: list[UUID],
    options: SearchOptions | None = None,
    *,
    generation_ids: set[UUID] | None = None,
) -> list[Document]:
    actor = _active_actor(session, actor_id)
    allowed_libraries = _lock_libraries(session, knowledge_base_ids)
    if not allowed_libraries:
        return []
    query = (
        select(Document)
        .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
        .where(Document.status == "active", KnowledgeBase.status == "active")
    )
    query = query.where(Document.knowledge_base_id.in_(allowed_libraries))
    if generation_ids is not None:
        query = query.where(Document.current_generation_id.in_(generation_ids))
    if options is not None:
        # 检索仅读取归属与发布指针，列表接口仍返回完整文档。
        query = query.options(
            load_only(Document.knowledge_base_id, Document.current_generation_id)
        )
        query = query.outerjoin(
            IndexGeneration, IndexGeneration.id == Document.current_generation_id
        )
        if options.project_tag is not None:
            query = query.where(KnowledgeBase.project_tag == options.project_tag)
        if options.product_version is not None:
            query = query.where(
                IndexGeneration.product_version == options.product_version
            )
        if options.unknown_version:
            query = query.where(IndexGeneration.product_version.is_(None))
        if options.document_types:
            query = query.where(
                IndexGeneration.document_type.in_(options.document_types)
            )
    elif not actor.is_admin:
        # 列表与统计口径一致，首次发布前仅提交人和管理员可见文档名。
        own_documents = (
            select(IndexGeneration.document_id)
            .join(DocumentUpload, DocumentUpload.id == IndexGeneration.upload_id)
            .where(
                DocumentUpload.knowledge_base_id.in_(allowed_libraries),
                DocumentUpload.uploaded_by == actor_id,
                DocumentUpload.status != "deleted",
            )
        )
        query = query.where(
            or_(
                Document.current_generation_id.is_not(None),
                Document.id.in_(own_documents),
            )
        )
    return list(session.scalars(query.with_for_update(read=True, of=Document)))


def _lock_libraries(session: Session, ids: list[UUID]) -> list[UUID]:
    """读取也先锁库再锁文档，避免JOIN行锁顺序与删除/发布形成环路。"""
    query = select(KnowledgeBase.id).where(KnowledgeBase.status == "active")
    if ids:
        query = query.where(KnowledgeBase.id.in_(ids))
    return list(
        session.scalars(query.order_by(KnowledgeBase.id).with_for_update(read=True))
    )


def list_documents(
    engine: Engine, actor_id: UUID, knowledge_base_id: UUID
) -> list[Document]:
    """只列当前公开库中的有效逻辑文档，不包含待审原件。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        return _visible_documents(session, actor_id, [knowledge_base_id])


def search(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    query: str,
    knowledge_base_ids: list[UUID],
    top_k: int,
    *,
    cancelled: Event | None = None,
    options: SearchOptions | None = None,
) -> list[SearchHit]:
    """供问答复用；不把管理员调试结果送入模型。"""
    return search_detailed(
        engine,
        settings,
        actor_id,
        query,
        knowledge_base_ids,
        top_k,
        cancelled=cancelled,
        options=options,
    ).results


def search_detailed(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    query: str,
    knowledge_base_ids: list[UUID],
    top_k: int,
    *,
    cancelled: Event | None = None,
    options: SearchOptions | None = None,
    debug: bool = False,
    for_context: bool = False,
    reserve: Callable[[str, int], None] | None = None,
) -> SearchResult:
    """候选集受当前代次白名单约束，返回正文前再检查权限和发布指针。"""
    if not knowledge_base_ids:
        raise ConflictError("请选择至少一个知识库")

    def check_cancelled() -> None:
        if cancelled is not None and cancelled.is_set():
            raise InterruptedError("检索已取消")

    def reserve_and_check(
        component: str, amount: int, expected: set[UUID], filters: SearchOptions
    ) -> None:
        """预留可能被账本行锁阻塞；外发前须重新核对所选库、筛选与代次。"""
        reserve_tokens(component, amount)
        check_cancelled()
        with Session(engine) as session, session.begin():
            current = _visible_documents(
                session,
                actor_id,
                knowledge_base_ids,
                filters,
                generation_ids=expected if component == "rerank" else None,
            )
            if not expected.issubset({doc.current_generation_id for doc in current}):
                raise NotFoundError("来源已更新、删除或不可用")
        check_cancelled()

    started = time.monotonic()
    options = options or SearchOptions()
    mode = options.mode or settings.retrieval_mode
    rerank = settings.rerank_enabled if options.rerank is None else options.rerank
    expand = (
        settings.context_expand_enabled
        if options.expand_context is None
        else options.expand_context
    )
    request_id = str(uuid4())
    timings: dict[str, int] = {}
    check_cancelled()
    signature = space_signature(settings)
    with Session(engine) as session, session.begin():
        if debug:
            require_admin(session, actor_id)
        documents = _visible_documents(session, actor_id, knowledge_base_ids, options)
        generation_ids = [
            doc.current_generation_id for doc in documents if doc.current_generation_id
        ]
        generations = list(
            session.execute(
                select(
                    IndexGeneration.space_signature, IndexGeneration.lexical_version
                ).where(IndexGeneration.id.in_(generation_ids))
            )
        )
        if any(generation.space_signature != signature for generation in generations):
            raise ConflictError("当前嵌入配置与已发布索引不一致，请完成重建后检索")
        if mode != "vector" and any(
            generation.lexical_version != LEXICAL_VERSION for generation in generations
        ):
            raise ConflictError("所选范围含旧关键词索引，请由管理员重建后再检索")
    if not generations:
        return SearchResult(
            [],
            mode,
            request_id,
            {"total_ms": round((time.monotonic() - started) * 1000)},
        )
    # 问答传入共享账本，独立检索在这里创建。两条路径都要在外发前预留。
    reserve_tokens = (
        reserve
        or DeepBudget(
            engine, actor_id, settings, cancelled or Event(), deep=False
        ).reserve
    )
    check_cancelled()
    client = create_vector_client(settings)
    try:
        assert settings.embedding_dimensions is not None
        store = VectorStore(client, "zhiju_" + signature, settings.embedding_dimensions)
        vector_hits: list[VectorHit] = []
        keyword_hits: list[VectorHit] = []
        limit = max(20, top_k, settings.rerank_candidate_count if rerank else 0)
        if mode in ("vector", "hybrid"):
            lane_started = time.monotonic()
            with EmbeddingClient(settings) as embedding:
                check_cancelled()
                reserve_and_check(
                    "embedding",
                    len(query.encode("utf-8")),
                    set(generation_ids),
                    options,
                )
                vector = embedding.embed_query(query)
                check_cancelled()
                vector_hits = store.search(vector, generation_ids, limit)
            timings["vector_ms"] = round((time.monotonic() - lane_started) * 1000)
        check_cancelled()
        if mode in ("keyword", "hybrid"):
            lane_started = time.monotonic()
            keyword_hits = store.search_keywords(query, generation_ids, limit)
            timings["keyword_ms"] = round((time.monotonic() - lane_started) * 1000)
        if mode == "hybrid":
            hits = fuse_ranks(vector_hits, keyword_hits)
        elif mode == "vector":
            hits = [
                RankedHit(hit.id, hit.score, vector_rank=rank, vector_score=hit.score)
                for rank, hit in enumerate(vector_hits, 1)
            ]
        else:
            hits = [
                RankedHit(hit.id, hit.score, keyword_rank=rank, keyword_score=hit.score)
                for rank, hit in enumerate(keyword_hits, 1)
            ]
    finally:
        client.close()
    check_cancelled()
    with Session(engine) as session, session.begin():
        if debug:
            require_admin(session, actor_id)
        current = _visible_documents(session, actor_id, knowledge_base_ids, options)
        allowed = {
            doc.current_generation_id: doc
            for doc in current
            if doc.current_generation_id
        }
        # 按当前发布范围一次取回候选，数据库返回顺序与检索排名无关。
        statement = (
            select(
                DocumentChunk,
                IndexGeneration.product_version,
                IndexGeneration.document_type,
                DocumentUpload.id,
                DocumentUpload.original_name,
                IndexGeneration.chunk_count,
            )
            .join_from(DocumentChunk, IndexGeneration)
            .join(DocumentUpload)
            .where(
                DocumentChunk.id.in_([hit.id for hit in hits]),
                DocumentChunk.generation_id.in_(allowed),
                DocumentUpload.status == "parsed",
            )
        )
        by_id = (
            {row[0].id: row for row in session.execute(statement)}
            if hits and allowed
            else {}
        )
        result: list[SearchHit] = []
        pdf_ordinals: dict[UUID, tuple[int, int]] = {}
        for rank, hit in enumerate(hits, 1):
            row = by_id.get(hit.id)
            if row is None:
                continue
            chunk, product_version, document_type, upload_id, filename, count = row
            document = allowed[chunk.generation_id]
            if document_type == "pdf":
                pdf_ordinals[chunk.id] = chunk.ordinal, count
            result.append(
                SearchHit(
                    chunk_id=chunk.id,
                    document_id=document.id,
                    generation_id=chunk.generation_id,
                    upload_id=upload_id,
                    knowledge_base_id=document.knowledge_base_id,
                    filename=filename,
                    text=chunk.text,
                    start_offset=chunk.start_offset,
                    end_offset=chunk.end_offset,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    title_path=json.loads(chunk.title_path),
                    score=hit.score,
                    score_kind={"vector": "cosine", "keyword": "bm25", "hybrid": "rrf"}[
                        mode
                    ],
                    product_version=product_version,
                    document_type=document_type,
                    vector_rank=hit.vector_rank,
                    vector_score=hit.vector_score,
                    keyword_rank=hit.keyword_rank,
                    keyword_score=hit.keyword_score,
                    retrieval_rank=rank,
                )
            )
            if len(result) == (
                max(top_k, settings.rerank_candidate_count) if rerank else limit
            ):
                break
    # 正文已授权后才发送到重排；数据库事务不跨越网络调用。
    status = "empty" if rerank and not result else "disabled"
    usage: dict[str, int] | None = None
    refused_reason: str | None = None
    check_cancelled()
    if rerank and result:
        rerank_started = time.monotonic()
        try:
            with RerankClient(settings) as reranker:
                check_cancelled()
                # 重排可能按查询与每个候选成对计量，用 UTF-8 字节保守预留。
                units = len(query.encode("utf-8")) * len(result) + sum(
                    len(hit.text.encode("utf-8")) for hit in result
                )
                reserve_and_check(
                    "rerank", units, {hit.generation_id for hit in result}, options
                )
                ranked = reranker.rerank(query, [hit.text for hit in result])
            check_cancelled()
            result = [
                replace(
                    result[index],
                    rerank_rank=rank,
                    rerank_score=score,
                    score=score,
                    score_kind="rerank",
                )
                for rank, (index, score) in enumerate(ranked.ranking, 1)
            ]
            usage, status = ranked.usage, "applied"
        except DeepBudgetExceeded as error:
            # 跳过付费重排；按原始排名经过下方的最终筛选才能随拒绝原因返回。
            refused_reason, status = error.reason, "budget_skipped"
        except RerankError as error:
            check_cancelled()
            status = "fallback_" + error.code
        timings["rerank_ms"] = round((time.monotonic() - rerank_started) * 1000)
    check_cancelled()
    with Session(engine) as session, session.begin():
        if debug:
            require_admin(session, actor_id)
        current = _visible_documents(
            session,
            actor_id,
            knowledge_base_ids,
            options,
            generation_ids={hit.generation_id for hit in result},
        )
        allowed_ids = {doc.current_generation_id for doc in current}
        candidates = [hit for hit in result if hit.generation_id in allowed_ids]
        final = candidates[:top_k]
        neighbours: list[SearchHit] = []
        tables: dict[UUID, list[PdfTable]] = {}
        if expand:
            final = [
                _expand_hit(session, hit, settings.context_expansion_characters)
                for hit in final
            ]
        elif (for_context or debug) and options.expand_context is None and pdf_ordinals:
            neighbours = _pdf_neighbours(session, final, pdf_ordinals)
            # 只批读本次最终可见代次的网格，正文仍完全来自授权分块。
            uploads = {h.upload_id for h in final if h.document_type == "pdf"}
            if uploads:
                grids = session.execute(
                    select(
                        DocumentUpload.id, DocumentUpload.parse_report["tables"]
                    ).where(DocumentUpload.id.in_(uploads))
                )
                tables = {
                    uid: TypeAdapter(list[PdfTable]).validate_python(raw)
                    for uid, raw in grids
                    if raw
                }
    timings["total_ms"] = round((time.monotonic() - started) * 1000)
    logger.info(
        json.dumps(
            {
                "event": "retrieval_finished",
                "request_id": request_id,
                "mode": mode,
                "rerank_status": status,
                "rerank_model": settings.rerank_model if rerank else None,
                "rerank_usage": usage,
                "candidate_count": len(candidates),
                "result_count": len(final),
                "timings": timings,
                "cost": "unknown",
            }
        )
    )
    response = SearchResult(
        final, mode, request_id, timings, candidates, status, usage, neighbours, tables
    )
    if refused_reason is not None:
        raise DeepBudgetExceeded(refused_reason, response)
    return response


def _pdf_neighbours(
    session: Session, hits: Sequence[SearchHit], ordinals: dict[UUID, tuple[int, int]]
) -> list[SearchHit]:
    """在授权代次内批读邻块，带上首尾可能出现的适用条件，不改变检索排名。"""
    seeds = {h.generation_id: h for h in hits if h.chunk_id in ordinals}
    positions: set[tuple[UUID, int]] = set()
    for hit in hits:
        if hit.chunk_id in ordinals:
            ordinal, count = ordinals[hit.chunk_id]
            for index in (*range(ordinal - 4, ordinal + 5), 0, 1, count - 1):
                positions.add((hit.generation_id, index))
    if not positions:
        return []
    known = {h.chunk_id for h in hits}
    chunks = session.scalars(
        select(DocumentChunk).where(
            tuple_(DocumentChunk.generation_id, DocumentChunk.ordinal).in_(positions)
        )
    )
    result = []
    for chunk in chunks:
        if chunk.id in known:
            continue
        seed = seeds[chunk.generation_id]
        result.append(
            SearchHit(
                chunk_id=chunk.id,
                document_id=seed.document_id,
                generation_id=chunk.generation_id,
                upload_id=seed.upload_id,
                knowledge_base_id=seed.knowledge_base_id,
                filename=seed.filename,
                text=chunk.text,
                start_offset=chunk.start_offset,
                end_offset=chunk.end_offset,
                start_line=chunk.start_line,
                end_line=chunk.end_line,
                title_path=json.loads(chunk.title_path),
                score=0,
                score_kind="context",
                product_version=seed.product_version,
                document_type="pdf",
            )
        )
    return result


def _expand_hit(session: Session, hit: SearchHit, maximum: int) -> SearchHit:
    """只读同代次相邻片段的原文区间；有限扩展不能剪掉检索命中本身。"""
    seed = session.get(DocumentChunk, hit.chunk_id)
    upload = session.get(DocumentUpload, hit.upload_id)
    if seed is None or upload is None or upload.parsed_text is None:
        raise NotFoundError("来源已不可用")
    neighbours = list(
        session.scalars(
            select(DocumentChunk).where(
                DocumentChunk.generation_id == hit.generation_id,
                DocumentChunk.ordinal.between(seed.ordinal - 1, seed.ordinal + 1),
            )
        )
    )
    first = min(item.start_offset for item in neighbours)
    last = max(item.end_offset for item in neighbours)
    budget = max(maximum, hit.end_offset - hit.start_offset)
    start = max(first, hit.start_offset - (budget - len(hit.text)) // 2)
    end = min(last, start + budget)
    start = max(first, end - budget)
    source = upload.parsed_text
    lines = [0] + [match.end() for match in re.finditer(r"\r\n|\r|\n", source)]
    return replace(
        hit,
        text=source[start:end],
        start_offset=start,
        end_offset=end,
        start_line=bisect_right(lines, start),
        end_line=bisect_right(lines, end - 1),
        expanded=start != hit.start_offset or end != hit.end_offset,
    )


def validate_sources(
    engine: Engine, actor_id: UUID, sources: Sequence[tuple[UUID, UUID]]
) -> None:
    """只复核当前来源的可见性，不为流式心跳反复加载原文。"""
    with Session(engine) as session, session.begin():
        _active_actor(session, actor_id)
        if not sources:
            return
        current = session.execute(
            select(Document.id, Document.current_generation_id)
            .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
            .join(IndexGeneration, IndexGeneration.id == Document.current_generation_id)
            .join(DocumentUpload, DocumentUpload.id == IndexGeneration.upload_id)
            .where(
                Document.id.in_([item[0] for item in sources]),
                Document.status == "active",
                KnowledgeBase.status == "active",
                DocumentUpload.status == "parsed",
            )
        )
        if not set(sources).issubset({(row[0], row[1]) for row in current}):
            raise NotFoundError("来源已更新、删除或不可用")


def read_source(
    engine: Engine, actor_id: UUID, document_id: UUID, generation_id: UUID
) -> str:
    """读取明确代次的原文；历史读取不改变问答的当前代次校验。"""
    return read_source_record(engine, actor_id, document_id, generation_id)[0]


def _source_upload(
    session: Session,
    actor_id: UUID,
    document_id: UUID,
    generation_id: UUID,
    *,
    tables: bool = False,
) -> tuple[DocumentUpload, str]:
    """原文与表格共用发布代次和授权检查，按需读取正文或解析报告。"""
    _active_actor(session, actor_id)
    library_id = session.scalar(
        select(Document.knowledge_base_id).where(Document.id == document_id)
    )
    if library_id is None or not _lock_libraries(session, [library_id]):
        raise NotFoundError("来源不存在或已失效")
    document = session.scalar(
        select(Document)
        .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
        .where(
            Document.id == document_id,
            Document.status == "active",
            KnowledgeBase.status == "active",
        )
        .with_for_update(read=True, of=Document)
    )
    if document is None:
        raise NotFoundError("来源不存在或已失效")
    generation = session.get(IndexGeneration, generation_id)
    if (
        generation is None
        or generation.document_id != document_id
        or generation.status not in ("published", "retired")
    ):
        raise NotFoundError("来源已删除或不可用")
    fields = (
        load_only(DocumentUpload.parse_report)
        if tables
        else load_only(
            DocumentUpload.parsed_text,
            DocumentUpload.content_hash,
            DocumentUpload.source_url,
            DocumentUpload.fetched_at,
        )
    )
    upload = session.scalar(
        select(DocumentUpload)
        .options(fields)
        .where(
            DocumentUpload.id == generation.upload_id,
            DocumentUpload.status == "parsed",
            DocumentUpload.parsed_text.is_not(None),
        )
    )
    if upload is None:
        raise NotFoundError("来源不可用")
    state = (
        "current" if document.current_generation_id == generation_id else "historical"
    )
    return upload, state


def read_source_snapshot(
    engine: Engine, actor_id: UUID, document_id: UUID, generation_id: UUID
) -> tuple[str, str, dict[str, str]]:
    """仅已发布过且仍保留的授权来源可读，绝不跳转到同名或当前新文件。"""
    with Session(engine) as session, session.begin():
        upload, state = _source_upload(session, actor_id, document_id, generation_id)
        metadata = {"X-Source-Hash": upload.content_hash}
        if upload.source_url:
            metadata["X-Source-Url"] = upload.source_url
        if upload.fetched_at:
            metadata["X-Source-Fetched-At"] = upload.fetched_at.isoformat()
        return cast(str, upload.parsed_text), state, metadata


def read_source_tables(
    engine: Engine,
    actor_id: UUID,
    document_id: UUID,
    generation_id: UUID,
    *,
    start_offset: int = 0,
    end_offset: int | None = None,
) -> tuple[list[PdfTable], str]:
    """按原文半开区间筛选表格，保留整张表的坐标和合并关系。"""
    with Session(engine) as session, session.begin():
        upload, state = _source_upload(
            session, actor_id, document_id, generation_id, tables=True
        )
        grids = (upload.parse_report or {}).get("tables", [])
    tables = TypeAdapter(list[PdfTable]).validate_python(grids)
    return [
        table
        for table in tables
        if table.cells
        and table.cells[-1].end_offset > start_offset
        and (end_offset is None or table.cells[0].start_offset < end_offset)
    ], state


def read_source_record(
    engine: Engine, actor_id: UUID, document_id: UUID, generation_id: UUID
) -> tuple[str, str]:
    """兼容内部原文读取；网页元数据由同一授权事务取得。"""
    text, state, _ = read_source_snapshot(engine, actor_id, document_id, generation_id)
    return text, state
