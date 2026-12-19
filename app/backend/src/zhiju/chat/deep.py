"""有界的只读检索循环；局部分解后允许一次证据驱动的模型决策。"""

import re
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from itertools import zip_longest
from uuid import UUID

from zhiju.chat.deep_planner import PlanDecision
from zhiju.chat.types import ChatRequest
from zhiju.file_rag.lexical import lexical_text
from zhiju.file_rag.vector_store import VectorStoreError
from zhiju.knowledge_base.retrieval_types import (
    DeepBudgetExceeded,
    SearchHit,
    SearchMode,
    SearchResult,
)
from zhiju.model_gateway.chat import ChatModelError
from zhiju.model_gateway.embeddings import EmbeddingError
from zhiju.settings import Settings

MAX_ROUNDS = 3
MAX_CALLS = 6
MAX_QUERY_BYTES = 4096

# 尽量保留版本、路径和配置键的内部标点。英语 and 仅拆分并列问题。
_CLAUSE = re.compile(
    r"[？?！!；;。\n]+|[，,]\s*(?:并且|另外|以及|并)?|以及|并且|同时|"
    r"\s+and\s+(?=what|why|when|where|how|which|does|is\b)",
    re.I,
)
_FILLER = re.compile(
    r"请问|请说明|分别|各自|是多少|有哪些|是什么|多少|如何|怎么|为什么|是否|"
    r"应该|需要|可以|进行|对应的|的|吗|呢|"
    r"(?<![\w./:#+-])(?:what|why|how|is|are|do|does|the|a|an|of|for|which|please)(?![\w./:#+-])",
    re.I,
)
_WORD = re.compile(r"[\u3400-\u9fff]+|[A-Za-z0-9_][A-Za-z0-9_.:#/+\-]*")
_PARALLEL = re.compile(r"(.+?)(?:和|与|及|、)(.+?)(分别|各自)(.*)")


def _key(query: str) -> str:
    return " ".join(query.casefold().split()).strip(" 。.？！?!；;")


def _matches(term: str, evidence: set[str]) -> bool:
    if term.isascii():
        # 版本、错误码、参数名必须完整命中，部分标识符不能代替另一项。
        return term.strip(".:") in evidence
    grams = set(lexical_text(term).split())
    # 中文没有天然空格。允许语序和虚词变化，短术语仍须精确命中。
    return len(grams & evidence) >= max(min(2, len(grams)), (len(grams) * 2 + 2) // 3)


@dataclass
class _Facet:
    """保留原问片段；精简查询只允许使用其中的词项。"""

    text: str
    terms: list[str]
    attempts: int = 0
    matched: set[str] = field(default_factory=set)
    covered: bool = False

    def observe(self, evidence: Sequence[set[str]]) -> None:
        # 至少一条证据须覆盖该主题；不把几条互不相关的零散命中当作答全。
        for tokens in evidence:
            overlap = {term for term in self.terms if _matches(term, tokens)}
            if len(overlap) > len(self.matched):
                self.matched = overlap
            if len(overlap) == len(self.terms) and self.terms:
                self.covered = True
                return

    def query(self, question: str, history: str) -> str:
        # 先查原子问题，然后仅补没有命中的用户词项；最后才回看完整限定条件。
        if self.attempts == 0:
            return f"{history}{self.text}"
        if self.attempts == 1:
            missing = " ".join(term for term in self.terms if term not in self.matched)
            return f"{history}{missing}" if missing else ""
        return question


def _decompose(question: str) -> list[_Facet]:
    seen: set[str] = set()
    facets: list[_Facet] = []
    clauses: list[str] = []
    for clause in _CLAUSE.split(question):
        pair = (
            _PARALLEL.fullmatch(clause)
            if "分别" in clause or "各自" in clause
            else None
        )
        if pair:
            left, right, _, suffix = pair.groups()
            prefix, separator, _ = left.rpartition("的")
            clauses.extend([left + suffix, prefix + separator + right + suffix])
        else:
            clauses.append(clause)
    for part in clauses:
        part = part.strip()
        key = _key(part)
        if key and key not in seen:
            terms = list(
                dict.fromkeys(_WORD.findall(_FILLER.sub(" ", part).casefold()))
            )
            facets.append(_Facet(part, terms))
            seen.add(key)
    return facets or [_Facet(question, [])]


def _merge(batches: Sequence[SearchResult], mode: SearchMode) -> SearchResult:
    """各查询按名次轮流取已授权命中，去重，不跨查询比较原始分数。"""
    hits: dict[UUID, SearchHit] = {}
    for row in zip_longest(*(batch.results for batch in batches)):
        for hit in row:
            if hit is not None:
                hits.setdefault(hit.chunk_id, hit)
    usage: Counter[str] = Counter()
    timings: Counter[str] = Counter()
    statuses = set()
    for batch in batches:
        timings.update(batch.timings)
        usage.update(batch.rerank_usage or {})
        statuses.add(batch.rerank_status)
    return SearchResult(
        list(hits.values()),
        mode,
        batches[0].request_id if batches else "",
        dict(timings),
        rerank_status=next(iter(statuses))
        if len(statuses) == 1
        else ("mixed" if statuses else "disabled"),
        rerank_usage=dict(usage) or None,
        pdf_neighbours=[hit for batch in batches for hit in batch.pdf_neighbours],
        pdf_tables={
            uid: grids for batch in batches for uid, grids in batch.pdf_tables.items()
        },
    )


async def iter_deep_search(
    request: ChatRequest,
    settings: Settings,
    search: Callable[[str], Awaitable[SearchResult]],
    check: Callable[[], Awaitable[None]],
    plan: Callable[[Sequence[str], SearchResult], Awaitable[PlanDecision]]
    | None = None,
) -> AsyncGenerator[tuple[SearchResult, dict[str, object]]]:
    """逐次返回授权复核后的快照；最后一个 stop_reason 说明终止原因。

    search 封闭用户、库与筛选范围，并在付费操作前预留配额。check 负责上层的
    授权/取消检查。超时、取消、来源失效及鉴权错误传播，调用方决定如何清除证据。
    """
    question = request.retrieval_question or request.question
    if request.selected_target:
        # 短答只负责选项。原问和确认信息一起检索，按已选对象和属性判断是否补查。
        focus = f"{request.selected_target} {request.target_attribute or ''}"
        facets = [_Facet(question, _WORD.findall(focus.casefold()))]
        history = ""
    else:
        facets = _decompose(request.question)
        # 普通追问在每个子查询前保留同范围历史，避免补查时丢失版本。
        history = (
            question.removesuffix(request.question)
            if question.endswith(request.question)
            else ""
        )
    mode = (
        request.options.mode if request.options else None
    ) or settings.retrieval_mode
    batches: list[SearchResult] = []
    seen: set[str] = set()
    queries: list[str] = []
    query_bytes = 0
    rounds = 0
    merged = _merge(batches, mode)
    planner_calls = 0
    planner_usage: dict[str, int] | None = None
    awaiting_decision = False
    pivot: _Facet | None = None
    pivot_query: str | None = None

    def snapshot(reason: str) -> tuple[SearchResult, dict[str, object]]:
        unresolved = [facet.text for facet in facets if not facet.covered]
        if awaiting_decision and not unresolved:
            # 词项虽均命中，规划超时或失败时不能误报所有复合问题都已经核对。
            unresolved = [facet.text for facet in facets]
        return merged, {
            "rounds": rounds,
            "tool_calls": len(queries),
            "stop_reason": reason,
            "queries": list(queries),
            "unresolved": [] if reason == "synthesize" else unresolved,
            "query_bytes": query_bytes,
            "query_byte_budget": MAX_QUERY_BYTES,
            "planner_calls": planner_calls,
            "planner_usage": planner_usage,
        }

    reason = "round_budget"
    for turn in range(1, MAX_ROUNDS + 1):
        # 每轮至多两次。未经检索的子问题优先，避免一个困难子问题耗光配额。
        pending = sorted((f for f in facets if not f.covered), key=lambda f: f.attempts)
        if pivot is not None:
            pending.remove(pivot)
            pending.insert(0, pivot)
        if not pending:
            reason = "complete"
            break
        previous_count = len(merged.results)
        calls_before = len(queries)
        for facet in pending:
            query = (
                f"{history}{pivot_query}"
                if facet is pivot and pivot_query
                else facet.query(question, history)
            )
            key = _key(query)
            if not key or key in seen:
                continue
            cost = len(query.encode("utf-8"))
            if query_bytes + cost > MAX_QUERY_BYTES:
                reason = "token_budget"
                break
            await check()
            rounds = turn
            seen.add(key)
            queries.append(query)
            query_bytes += cost
            # 先公布已授权的调用参数和上一次结果，超时中止时仍可说明在查什么。
            yield snapshot("searching")
            await check()
            try:
                batch = await search(query)
            except DeepBudgetExceeded as exc:
                if exc.partial is not None:
                    batches.append(exc.partial)
                    merged = _merge(batches, mode)
                    facet.observe(
                        [
                            set(lexical_text(hit.text).split())
                            for hit in exc.partial.results
                        ]
                    )
                reason = exc.reason
                break
            except EmbeddingError, VectorStoreError:
                reason = "tool_error"
                break
            await check()
            prior_ids = {hit.chunk_id for hit in merged.results}
            batches.append(batch)
            merged = _merge(batches, mode)
            facet.attempts += 1
            if facet is pivot:
                # 模型已判断首轮同词证据不足。补查只接受新片段中的衔接词/主题命中。
                novel = [hit for hit in batch.results if hit.chunk_id not in prior_ids]
                assert pivot_query is not None
                term = pivot_query.removeprefix(f"{facet.text} ").casefold()
                facet.covered = any(term in hit.text.casefold() for hit in novel)
                sources = novel
                pivot, pivot_query = None, None
            else:
                sources = batch.results
            facet.observe([set(lexical_text(hit.text).split()) for hit in sources])
            yield snapshot("searching")
            if len(queries) - calls_before == 2:
                break

        if reason != "round_budget":
            break
        # 命中与耗尽可以同时发生；绝不能因本轮命中而在硬上限后启动规划/回答。
        if query_bytes >= MAX_QUERY_BYTES:
            reason = "token_budget"
            break
        if len(queries) >= MAX_CALLS:
            reason = "call_budget"
            break
        if rounds >= MAX_ROUNDS:
            reason = "round_budget"
            break
        if (
            turn == 1
            and plan is not None
            and merged.results
            and (len(facets) > 1 or not all(f.covered for f in facets))
        ):
            planner_calls += 1
            awaiting_decision = True
            yield snapshot("searching")
            await check()
            try:
                decision = await plan(tuple(f.text for f in facets), merged)
            except DeepBudgetExceeded as exc:
                reason = exc.reason
                break
            except ChatModelError:
                reason = "tool_error"
                break
            await check()
            awaiting_decision = False
            planner_usage = decision.usage
            if decision.facet is None:
                reason = "synthesize"
                break
            pivot, pivot_query = facets[decision.facet], decision.query
            pivot.covered = False
            if not pivot_query or _key(f"{history}{pivot_query}") in seen:
                reason = "duplicate_query"
                break
        if all(f.covered for f in facets):
            reason = "complete"
            break
        if len(queries) == calls_before:
            reason = "duplicate_query"
            break
        if (
            turn > 1
            and len(merged.results) == previous_count
            and all(f.attempts for f in facets)
        ):
            reason = "no_new_evidence"
            break
    await check()
    yield snapshot(reason)
