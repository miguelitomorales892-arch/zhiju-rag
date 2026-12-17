"""纯上下文组织：同源去重、来源多样性、原文截断和完整提示词预算。"""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib.resources import files
from itertools import zip_longest
from uuid import UUID

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage

from zhiju.chat.citations import make_citations
from zhiju.chat.table_evidence import match_tables, prioritize_tables, table_rows
from zhiju.chat.types import Citation
from zhiju.file_rag.lexical import lexical_text
from zhiju.file_rag.pdf_tables import PdfTable
from zhiju.file_rag.token_budget import TokenCounter
from zhiju.knowledge_base.retrieval_types import SearchHit, SearchResult
from zhiju.settings import Settings

PROTOCOL_TOKEN_RESERVE = 256
MAX_EVIDENCE_FRAGMENTS = 5
INTERLEAVED_DOCUMENT_ORDER = "per_search_rerank_vector_query_coverage"


def order_context_candidates(result: SearchResult, query: str = "") -> SearchResult:
    """逐查询结合重排、向量文档和查询词覆盖，不跨查询比较分数。"""
    vector_hits = [hit for hit in result.results if hit.vector_rank is not None]
    if result.rerank_status != "applied" or not vector_hits:
        return result
    best: dict[UUID, SearchHit] = {}
    for hit in result.results:
        best.setdefault(hit.document_id, hit)
    vector_documents = dict.fromkeys(
        hit.document_id
        for hit in sorted(vector_hits, key=lambda hit: hit.vector_rank or 0)
    )
    representatives = [best[document] for document in vector_documents]
    ranked = result.results
    if query and any(hit.keyword_rank for hit in ranked):
        ordered = _cover_query(ranked, representatives[0], query)
    else:
        ordered = _interleave(ranked, representatives)
    return replace(result, results=ordered)


def _cover_query(
    ranked: Sequence[SearchHit], vector_leader: SearchHit, query: str
) -> list[SearchHit]:
    """保留两条重排头部和首个向量文档，再用未覆盖的查询词补充证据。"""
    terms = {term for term in lexical_text(query).split() if len(term) > 1}
    # 版本或报告期常只标在文件名上。只在本地补充匹配，不改写原文或重排请求。
    matches = {
        hit.chunk_id: terms.intersection(
            lexical_text(
                f"{hit.filename} {hit.product_version or ''} {hit.text}"
            ).split()
        )
        for hit in ranked
    }
    chosen = _interleave(ranked[:2], [vector_leader])
    covered = {term for hit in chosen for term in matches[hit.chunk_id]}
    remaining = {
        hit.chunk_id: (rank, hit)
        for rank, hit in enumerate(ranked, 1)
        if hit not in chosen
    }

    def priority(key: UUID) -> float:
        rank, hit = remaining[key]
        score = 1 / rank
        novel = matches[key] - covered
        # 单个中文双字词容易偶合。按新词占比加权关键词倒数排名，避免重复奖励。
        if hit.keyword_rank and (len(novel) >= 2 or any(t.isascii() for t in novel)):
            score += len(novel) / len(matches[key]) / hit.keyword_rank
        return score

    while remaining and len(chosen) < MAX_EVIDENCE_FRAGMENTS:
        key = max(remaining, key=priority)
        chosen.append(remaining.pop(key)[1])
        covered.update(matches[key])
    return [*chosen, *(hit for _, hit in remaining.values())]


def _interleave(
    ranked: Sequence[SearchHit], representatives: Sequence[SearchHit]
) -> list[SearchHit]:
    # 排名侧保留同一文档的互补小节，文档侧给其他来源留出位置。
    ordered: dict[UUID, SearchHit] = {}
    for pair in zip_longest(ranked, representatives):
        for hit in pair:
            if hit is not None:
                ordered.setdefault(hit.chunk_id, hit)
    return list(ordered.values())


class ContextBudgetError(Exception):
    """输入不能在配置预算内安全组织，禁止静默截断用户问题。"""


@dataclass(frozen=True)
class PreparedContext:
    citations: list[Citation]
    messages: list[BaseMessage]
    diagnostics: dict[str, object]


@lru_cache(maxsize=1)
def _prompt() -> str:
    return (
        files("zhiju.chat.prompts").joinpath("grounded.txt").read_text(encoding="utf-8")
    )


_QUOTED = re.compile(r'[“「《"\x60]([^“”「」《》"\x60\n]{2,32})[”」》"\x60]')
_IDENTIFIER = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:/+-]*")


def shared_mentions(citations: Sequence[Citation]) -> dict[str, list[str]]:
    """只索引原文中的同名线索，保留来源编号，不判断身份或关系。"""
    identifiers = [
        {word.rstrip(".:") for word in _IDENTIFIER.findall(item.text)}
        for item in citations
    ]
    names = dict.fromkeys(
        name for item in citations for name in _QUOTED.findall(item.text)
    )
    links: dict[str, list[str]] = {}
    for name in names:
        ids = [
            item.id
            for item, codes in zip(citations, identifiers, strict=True)
            if (name in codes if _IDENTIFIER.fullmatch(name) else name in item.text)
        ]
        if len(ids) >= 2:
            links[name] = ids
    # 型号按完整词项匹配，单独的数字与单位不形成关联。
    for code in sorted({word for codes in identifiers for word in codes}):
        if len(code) <= 32 and re.search("[a-zA-Z]", code) and re.search("[0-9]", code):
            ids = [
                item.id
                for item, codes in zip(citations, identifiers, strict=True)
                if code in codes
            ]
            if len(ids) >= 2:
                links[code] = ids
    return dict(list(links.items())[:8])


def _messages(
    question: str,
    citations: Sequence[Citation],
    user_context: dict[str, object] | None = None,
    mentions: dict[str, list[str]] | None = None,
    rows: list[str] | None = None,
) -> list[BaseMessage]:
    return [
        SystemMessage(_prompt()),
        HumanMessage(
            json.dumps(
                {
                    "evidence": [
                        {
                            "id": item.id,
                            "filename": item.filename,
                            "product_version": item.product_version,
                            **(
                                {"location": item.title_path[-1]}
                                if item.title_path
                                and item.filename.lower().endswith(".pdf")
                                else {}
                            ),
                            "text": item.text,
                        }
                        for item in citations
                    ],
                    **({"shared_mentions": mentions} if mentions else {}),
                    **({"table_rows": rows} if rows else {}),
                    **({"user_context": user_context} if user_context else {}),
                    "question": question,
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        ),
    ]


def _table_edge(text: str, *, end: bool) -> bool:
    """只找页边连续的多列布局，不推测单元格归属或改写原表。"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    edge = lines[-12:] if end else lines[:12]
    return (
        sum(len(re.split(r" {2,}|\t+|\|", line.strip("|"))) >= 3 for line in edge) >= 2
    )


def _join_pdf_spans(
    ranked: Sequence[SearchHit], limit: int, neighbours: Sequence[SearchHit] = ()
) -> dict[int, SearchHit]:
    """按原文偏移合并同页连续命中，让表头和数据行共享引用。沿用组内最佳名次。"""
    # 深入检索的不同查询可能重复命中同一块，或把先前的邻块提升为直接命中。
    hits = list(ranked)
    known = {hit.chunk_id for hit in hits}
    for hit in neighbours:
        if hit.chunk_id not in known:
            hits.append(hit)
            known.add(hit.chunk_id)
    pages: dict[tuple[UUID, str], list[int]] = {}
    for i, hit in enumerate(hits):
        if hit.document_type == "pdf" and hit.title_path and not hit.expanded:
            pages.setdefault((hit.generation_id, hit.title_path[-1]), []).append(i)
    result = dict(enumerate(hits))
    for positions in pages.values():
        first, *rest = sorted(positions, key=lambda i: hits[i].start_offset)
        for i in rest:
            left, right = result[first], hits[i]
            if (
                left.end_offset < right.start_offset
                or right.end_offset - left.start_offset > limit
            ):
                first = i
                continue
            # 切分重叠区只保留一次。首块标识与引用起点对应。
            del result[max(first, i)]
            first = min(first, i)
            result[first] = replace(
                left,
                text=left.text + right.text[left.end_offset - right.start_offset :],
                end_offset=max(left.end_offset, right.end_offset),
                end_line=max(left.end_line, right.end_line),
            )
    return result


def _same_table(left: str, right: str) -> bool:
    # 新版原文按同一张表的标记关联，旧索引保留布局判断。
    marker = r"^【表 (\d+) · 表头第 (\d+) 页】$"
    before = re.findall(marker, left, re.M)
    after = re.findall(marker, right, re.M)
    if before or after:
        return bool(before and after and before[-1] == after[0])
    return _table_edge(left, end=True) and _table_edge(right, end=False)


def _with_continuations(
    result: dict[int, SearchHit], ranked_count: int
) -> list[SearchHit]:
    # 补块只能与命中合并或补充相邻续表。页码和代次都要匹配，跨页各自引用。
    edges: dict[tuple[UUID, int], list[SearchHit]] = {}
    for hit in sorted(result.values(), key=lambda h: h.start_offset):
        if hit.document_type != "pdf" or not hit.title_path or hit.expanded:
            continue
        page = re.search(r"第\s*(\d+)\s*页", hit.title_path[-1])
        if page and hit.text.strip() != "# " + hit.title_path[-1]:
            edges.setdefault((hit.generation_id, int(page[1])), []).append(hit)
    partners: dict[UUID, list[SearchHit]] = {}
    for (generation, number), parts in edges.items():
        following = edges.get((generation, number + 1))
        if following and _same_table(parts[-1].text, following[0].text):
            left, right = parts[-1], following[0]
            partners.setdefault(left.chunk_id, []).append(right)
            partners.setdefault(right.chunk_id, []).append(left)
    ordered: dict[UUID, SearchHit] = {}
    for rank, hit in result.items():
        if rank < ranked_count:
            ordered.setdefault(hit.chunk_id, hit)
            for partner in partners.get(hit.chunk_id, []):
                ordered.setdefault(partner.chunk_id, partner)
    return list(ordered.values())


def _duplicate(hit: SearchHit, previous: SearchHit) -> bool:
    if hit.chunk_id == previous.chunk_id:
        return True
    if hit.generation_id != previous.generation_id:
        return False
    overlap = min(hit.end_offset, previous.end_offset) - max(
        hit.start_offset, previous.start_offset
    )
    if overlap > 0 and overlap >= 0.6 * min(len(hit.text), len(previous.text)):
        return True
    left, right = " ".join(hit.text.split()), " ".join(previous.text.split())
    if left == right:
        return True
    # 同版表格可能只有数值不同，不能用高文本相似度丢弃另一页。
    if hit.document_type == "pdf" or min(len(left), len(right)) < 40:
        return False
    a = {left[index : index + 3] for index in range(len(left) - 2)}
    b = {right[index : index + 3] for index in range(len(right) - 2)}
    return len(a & b) >= 0.9 * len(a | b)


def prepare_context(
    hits: Sequence[SearchHit],
    question: str,
    settings: Settings,
    *,
    user_context: dict[str, object] | None = None,
    pdf_neighbours: Sequence[SearchHit] = (),
    pdf_tables: dict[UUID, list[PdfTable]] | None = None,
    table_query: str | None = None,
    candidate_order_strategy: str = "retrieval_order",
) -> PreparedContext:
    """调用者已授权；完整JSON提示词、本地估算、输出与协议余量共同受限。"""
    try:
        counter = TokenCounter(settings.context_tokenizer_path)
    except ValueError:
        raise ContextBudgetError(
            "本地tokenizer配置不可用，请检查模型分词文件"
        ) from None
    input_limit = (
        settings.context_window_tokens
        - settings.llm_max_output_tokens
        - PROTOCOL_TOKEN_RESERVE
    )

    # 系统消息在选段和截断期间不变。动态消息仍按实际序列化结果整体计数。
    system_tokens = counter.count(_prompt())

    def input_count(citations: Sequence[Citation]) -> int:
        _, message = _messages(question, citations, user_context)
        return system_tokens + counter.count(str(message.content))

    if input_count([]) > input_limit:
        raise ContextBudgetError("问题与固定提示词超过上下文预算，请缩短问题或调整配置")
    unique: list[SearchHit] = []
    duplicates = 0
    spans = _join_pdf_spans(hits, settings.context_expansion_characters, pdf_neighbours)
    pages = list(spans.values())
    query = table_query or question
    matches = match_tables(pages, pdf_tables, query) if pdf_tables else []
    ranked = _with_continuations(spans, len(hits)) if pdf_neighbours else pages
    # 先安排文档多样性，再配对表头、续页与版本条款，避免重排拆散已选的证据。
    if candidate_order_strategy != INTERLEAVED_DOCUMENT_ORDER:
        representatives: dict[UUID, SearchHit] = {}
        for hit in ranked:
            representatives.setdefault(hit.document_id, hit)
        ranked = _interleave(ranked, list(representatives.values()))
    for hit in prioritize_tables(ranked, matches, pages, query):
        if not hit.text.strip():
            continue
        if any(_duplicate(hit, previous) for previous in unique):
            duplicates += 1
        else:
            unique.append(hit)
    citations: list[Citation] = []
    remaining_tokens, remaining_characters = settings.context_max_tokens, 6000
    truncated = 0

    def fit(hit: SearchHit) -> Citation | None:
        text = counter.prefix(hit.text[:remaining_characters], remaining_tokens)

        def citation_for(prefix: str) -> Citation:
            item = make_citations([replace(hit, text=prefix)])[0]
            return replace(item, id=f"E{len(citations) + 1}")

        if not text.strip():
            return None
        candidate = citation_for(text)
        if input_count([*citations, candidate]) > input_limit:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                prefix = text[:middle]
                if (
                    prefix.strip()
                    # BPE 合并可能在截断后变化，不能认为更短的前缀一定更省 token。
                    and counter.count(prefix) <= remaining_tokens
                    and input_count([*citations, citation_for(prefix)]) <= input_limit
                ):
                    low = middle
                else:
                    high = middle - 1
            text = text[:low]
            if not text.strip():
                return None
            candidate = citation_for(text)
        return candidate

    for hit in unique:
        if (
            len(citations) == MAX_EVIDENCE_FRAGMENTS
            or remaining_tokens <= 0
            or remaining_characters <= 0
        ):
            break
        candidate = fit(hit)
        if hit.document_type == "pdf" and (
            not candidate or candidate.end_offset < hit.end_offset
        ):
            # 前置表头不能挤掉本页排名最靠前的命中。预算不足时从原命中重新选段。
            for seed in hits:
                if (
                    seed.generation_id == hit.generation_id
                    and hit.start_offset
                    <= seed.start_offset
                    < seed.end_offset
                    <= hit.end_offset
                ):
                    if seed.start_offset > hit.start_offset and (
                        not candidate or candidate.end_offset < seed.end_offset
                    ):
                        candidate = fit(seed)
                    break
        if candidate is None:
            continue
        text = candidate.text
        citations.append(candidate)
        remaining_tokens -= counter.count(text)
        remaining_characters -= len(text)
        truncated += int(len(text) != len(hit.text))
    if unique and not citations:
        raise ContextBudgetError("剩余上下文预算无法容纳检索证据，请调整预算")
    # 先按原有预算选完证据，附加索引不能挤掉原文或改变引用顺序。
    mentions = shared_mentions(citations)
    rows = table_rows(citations, matches)
    messages = _messages(question, citations, user_context, mentions, rows)
    tokens = system_tokens + counter.count(str(messages[-1].content))
    if tokens > input_limit and rows:
        rows = []
        messages = _messages(question, citations, user_context, mentions)
        tokens = system_tokens + counter.count(str(messages[-1].content))
    if tokens > input_limit:
        mentions = {}
        messages = _messages(question, citations, user_context)
        tokens = input_count(citations)
    return PreparedContext(
        citations,
        messages,
        {
            "candidate_order_strategy": candidate_order_strategy,
            "token_count_method": counter.method,
            "tokenizer_sha256": counter.fingerprint,
            "input_tokens_estimate": tokens,
            "shared_mention_count": len(mentions),
            "table_row_count": len(rows),
            "evidence_tokens_estimate": settings.context_max_tokens - remaining_tokens,
            "evidence_budget_tokens": settings.context_max_tokens,
            "output_tokens_reserved": settings.llm_max_output_tokens,
            "protocol_tokens_reserved": PROTOCOL_TOKEN_RESERVE,
            "window_tokens": settings.context_window_tokens,
            "dropped_duplicates": duplicates,
            "truncated_fragments": truncated,
            "selected_chunk_ids": [str(item.chunk_id) for item in citations],
        },
    )
