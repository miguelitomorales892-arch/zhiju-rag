"""单轮问答编排：授权检索、证据约束、流式协议和动态失效检查。"""

import asyncio
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import aclosing, suppress
from dataclasses import asdict
from functools import partial
from threading import Event
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import Engine

from zhiju.auth.service import resolve_session
from zhiju.chat.budget import DeepBudget
from zhiju.chat.calculations import render_calculations
from zhiju.chat.citations import (
    CITATION_PATTERN,
    make_citations,
    normalize_model_labels,
    source_labels,
    validate_citations,
)
from zhiju.chat.clarification import (
    Clarification,
    IncompleteClarification,
    QuestionContext,
    SourceDependency,
)
from zhiju.chat.context import (
    INTERLEAVED_DOCUMENT_ORDER,
    order_context_candidates,
    prepare_context,
)
from zhiju.chat.deep import iter_deep_search
from zhiju.chat.deep_planner import PlanDecision, model_reservation, plan_next
from zhiju.chat.target_guard import answer_with_target
from zhiju.chat.types import ChatEvent, ChatRequest, Citation
from zhiju.core.errors import UnauthenticatedError
from zhiju.knowledge_base import retrieval
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded, SearchResult
from zhiju.model_gateway.chat import ChatModelClient, current_chat_circuit
from zhiju.settings import Settings

PROMPT_VERSION = "grounded-20261217"
logger = logging.getLogger("zhiju.chat")

# 保留分包末尾可能属于引用或代算开头的部分，其余正文立即交付。
_PENDING_MARKER = re.compile(r"(?:[`]+|~+|[【［](?:E[0-9]*)?|\{|\{\{(?:E[0-9]*\}?)?)\Z")
_CODE_DELIMITER = re.compile(r"(`+|~{3,})")


class AnswerProtocolError(Exception):
    """回答的状态对象或正文不符合约定。"""


def _normalize_answer_fields(value: dict[str, object]) -> None:
    """状态头和短答共用同一套字段兼容规则，不覆盖已有正文或来源。"""
    for alias, field in (("citations", "sources"), ("content", "answer")):
        if alias in value and field not in value:
            value[field] = value.pop(alias)
    if isinstance(value.get("status"), str):
        value["status"] = str(value["status"]).strip().lower()
    # 部分模型会为每种状态都填充空字段。只移除没有任何属性或候选的占位。
    metadata = value.get("clarification")
    if metadata in (None, "", [], {}) or (
        value.get("status") != "needs_clarification"
        and isinstance(metadata, dict)
        and set(metadata) <= {"attribute", "options"}
        and metadata.get("attribute") in (None, "")
        and metadata.get("options") in (None, [])
    ):
        value.pop("clarification", None)


class AnswerParser:
    """按 JSON 对象边界分离状态与正文，换行和网络分包都不决定边界。"""

    def __init__(self) -> None:
        self.status: str | None = None
        self.clarification: Clarification | None = None
        self.incomplete_clarification: IncompleteClarification | None = None
        self.sources: list[str] = []
        self._buffer = ""
        self._body_started = False
        self._code_delimiter = ""

    def feed(self, text: str) -> str:
        if self.status is None:
            self._buffer = (self._buffer + text).lstrip()
            if self._buffer and not self._buffer.startswith(("{", "`")):
                raise AnswerProtocolError("回答状态格式无效")
            # JSON 围栏也可能被拆成多个网络分包，等到闭合后一次去掉外壳。
            if "}" in text or "`" in text:
                self._read_header()
            if self.status is None:
                if len(self._buffer) > 2048:
                    raise AnswerProtocolError("回答状态头过长")
                return ""
            text, self._buffer = self._buffer, ""
        if not self._body_started:
            self._buffer += text
            if not self._buffer.strip() or not self._read_body_start():
                return ""
            text, self._buffer = self._buffer, ""
            self._body_started = True
        # 两种格式使用同一套代算规则。只暂留可能跨分包的标记，正文照常流出。
        text, self._buffer = self._buffer + text, ""
        start = text.rfind("{{=")
        if start >= 0 and "}}" not in text[start:]:
            text, self._buffer = text[:start], text[start:]
        elif pending := _PENDING_MARKER.search(text):
            text, self._buffer = text[: pending.start()], pending[0]
        text = self._normalize_prose(text)
        try:
            return render_calculations(text) if "{{=" in text else text
        except ValueError as exc:
            raise AnswerProtocolError("回答的算式无效") from exc

    def _normalize_prose(self, text: str) -> str:
        """行内代码和代码围栏里的模板保留原样，分隔符可能来自上一个包。"""
        parts = _CODE_DELIMITER.split(text)
        for i, part in enumerate(parts):
            if i % 2:
                if not self._code_delimiter:
                    self._code_delimiter = part
                elif part == self._code_delimiter:
                    self._code_delimiter = ""
            elif not self._code_delimiter:
                parts[i] = normalize_model_labels(part)
        return "".join(parts)

    def _read_body_start(self) -> bool:
        """兼容先报状态再发同状态短答。普通 JSON 示例和 Markdown 缩进保留原样。"""
        raw = self._buffer.lstrip()
        if raw.startswith("{") and not raw.startswith("{{"):
            try:
                data, end = json.JSONDecoder(strict=False).raw_decode(raw[:2048])
            except json.JSONDecodeError:
                if len(raw) < 2048:
                    return False
            else:
                if isinstance(data, dict):
                    _normalize_answer_fields(data)
                if (
                    isinstance(data, dict)
                    and (
                        data.get("status") == self.status
                        or ("status" not in data and data.get("sources"))
                    )
                    and isinstance(data.get("answer"), str)
                ):
                    # 已识别为短答时，不能把冲突的候选或其他控制字段当正文交付。
                    if set(data) - {"status", "answer", "sources"}:
                        raise AnswerProtocolError("短答字段与回答状态不符")
                    try:
                        labels = source_labels(data.get("sources"))
                    except ValueError as exc:
                        raise AnswerProtocolError("回答的来源无效") from exc
                    self.sources = list(dict.fromkeys(self.sources + labels))
                    self._buffer = data["answer"] + raw[end:]
                    return True
        self._buffer = self._buffer.lstrip(" \t\r").removeprefix("\n")
        return True

    def _read_header(self) -> None:
        if self._buffer.startswith("`"):
            opening, _, content = self._buffer.partition("\n")
            enclosed, closing, tail = content.partition("\n```")
            if not closing:
                return
            if opening.strip().lower() not in {"```", "```json"}:
                raise AnswerProtocolError("回答状态格式无效")
            self._buffer = enclosed.strip() + tail
        try:
            # 供应商可能在 JSON 字符串中直接输出正文换行，仍按完整对象边界解析。
            value, end = json.JSONDecoder(strict=False).raw_decode(self._buffer[:2048])
        except json.JSONDecodeError:
            return  # 还可能缺少外层对象的结尾，流结束时统一判定。
        if not isinstance(value, dict):
            raise AnswerProtocolError("回答状态格式无效")
        _normalize_answer_fields(value)
        # 带明确来源的完整短答可省略 answered。其他状态、未知值和补问仍须明确。
        if (
            set(value) <= {"answer", "sources"}
            and isinstance(value.get("answer"), str)
            and value["answer"].strip()
            and (
                value.get("sources")
                or CITATION_PATTERN.search(normalize_model_labels(value["answer"]))
            )
        ):
            value["status"] = "answered"
        if set(value) - {"status", "clarification", "answer", "sources"} or value.get(
            "status"
        ) not in (
            "answered",
            "insufficient_evidence",
            "needs_clarification",
            "conflicting_evidence",
        ):
            raise AnswerProtocolError("回答状态无效")
        answer = value.get("answer")
        if answer is not None and not isinstance(answer, str):
            raise AnswerProtocolError("回答正文应为文本")
        try:
            self.sources = source_labels(value.get("sources"))
        except ValueError as exc:
            raise AnswerProtocolError("回答的来源无效") from exc
        if value.get("clarification") is not None:
            if value["status"] != "needs_clarification":
                raise AnswerProtocolError("非澄清回答不能附带候选")
            try:
                metadata = value["clarification"]
                options = (
                    metadata.get("options") if isinstance(metadata, dict) else None
                )
                # 仅数量不足有独立恢复契约；其他类型、字段和候选错误仍拒绝。
                if isinstance(options, list) and len(options) < 2:
                    self.incomplete_clarification = (
                        IncompleteClarification.model_validate(metadata)
                    )
                else:
                    self.clarification = Clarification.model_validate(metadata)
            except ValueError:
                raise AnswerProtocolError("澄清候选格式无效") from None
        self.status = value["status"]
        # 短答允许先写完整的用户可见答案再判断状态，沿用相同的引用校验和存储。
        self._buffer = (answer or "") + self._buffer[end:]

    def finish(self) -> str:
        """结尾的普通左括号属于正文，截断的算式不能直接显示。"""
        if self.status is None:
            raise AnswerProtocolError("回答状态格式无效")
        if self._buffer.startswith("{{="):
            raise AnswerProtocolError("回答的算式不完整")
        return self._buffer


async def complete_thread[T](operation: Callable[[], T], cancelled: Event) -> T:
    """取消协程时仍等待已启动的同步工作结束，防止提前释放资源配额。"""
    task = asyncio.create_task(asyncio.to_thread(operation))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        cancelled.set()
        # 撤权监视器、断连和应用关闭可能重复取消；同步线程无法强制终止，
        # 所以每次收尾等待都要隔离取消，直到真实工作退出后才归还名额。
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        with suppress(Exception, asyncio.CancelledError):
            task.result()
        raise


def validate_access(
    engine: Engine,
    actor_id: UUID,
    token: SecretStr,
    citations: Sequence[Citation],
    supporting_sources: Sequence[tuple[UUID, UUID]] = (),
) -> None:
    """会话与资料均复查；账号 ID 本身不足以证明会话仍有效。"""
    if resolve_session(engine, token.get_secret_value()).id != actor_id:
        raise UnauthenticatedError("请重新登录")
    sources = {(item.document_id, item.generation_id) for item in citations}
    sources.update(supporting_sources)
    retrieval.validate_sources(engine, actor_id, list(sources))


def _stopped_answer(
    trace: dict[str, object], citations: Sequence[Citation]
) -> ChatEvent:
    """预算或工具故障后只呈现已授权的来源与待查问题，不再发起计费调用。"""
    failed = trace["stop_reason"] == "tool_error"
    answer = "检索工具未能完成。" if failed else "本次深入检索已达到预算上限。"
    if citations:
        answer += (
            " 已取得的来源：" + "、".join(f"[{item.id}]" for item in citations) + "。"
        )
    pending = trace.get("unresolved")
    if isinstance(pending, list) and pending:
        answer += "\n待核对：" + "；".join(str(item) for item in pending)
    return ChatEvent(
        "done",
        {
            "status": "search_incomplete",
            "answer": answer,
            "citation_ids": [item.id for item in citations],
            "usage": None,
        },
    )


async def stream_answer(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    session_token: SecretStr,
    request: ChatRequest,
) -> AsyncIterator[ChatEvent]:
    """输出业务事件；调用者负责关闭生成器并把业务错误转换为终止事件。"""
    started = time.monotonic()
    request_id = str(request.request_id or uuid4())
    cancelled = Event()
    citations: list[Citation] = []
    monitor_error: list[Exception] = []
    owner = asyncio.current_task()
    assert owner is not None
    outcome = "failed"
    usage: dict[str, int] | None = None
    target_usage: dict[str, int] | None = None
    target_route: str | None = None
    target_reason: str | None = None
    clarification_recovery: str | None = None
    first_text_ms: int | None = None
    retrieval_ms = 0
    rerank_status = "not_started"
    rerank_usage: dict[str, int] | None = None
    context_tokens: object = None
    candidate_order_strategy = "retrieval_order"
    budget = DeepBudget(engine, actor_id, settings, cancelled, deep=request.deep_search)
    trace: dict[str, object] = {}

    supporting_sources: list[tuple[UUID, UUID]] = []

    def check_access() -> None:
        # 补查词也可能来自未进入最终五条引用的片段，补查期间保留全部来源的复核。
        validate_access(
            engine,
            actor_id,
            session_token,
            citations,
            (*supporting_sources, *request.clarification_sources),
        )
        if request.turn_id is not None:
            from zhiju.chat.private_store import validate_turn

            validate_turn(engine, actor_id, request.turn_id)

    def reserve(component: str, amount: int) -> None:
        budget.reserve(component, amount)
        # 日额度可能等待并发事务，实际发送前再复查。
        check_access()

    async def search(query: str) -> SearchResult:
        nonlocal candidate_order_strategy
        result = await complete_thread(
            lambda: retrieval.search_detailed(
                engine,
                settings,
                actor_id,
                query,
                request.knowledge_base_ids,
                settings.rerank_candidate_count,
                cancelled=cancelled,
                options=request.options,
                for_context=True,
                reserve=reserve,
            ),
            cancelled,
        )
        ordered = order_context_candidates(result, query)
        if ordered is not result:
            candidate_order_strategy = INTERLEAVED_DOCUMENT_ORDER
        return ordered

    async def check() -> None:
        await complete_thread(check_access, cancelled)

    async def plan(facets: Sequence[str], result: SearchResult) -> PlanDecision:
        async def authorize(amount: int) -> None:
            await complete_thread(partial(reserve, "planner", amount), cancelled)

        return await plan_next(
            settings,
            request.retrieval_question or request.question,
            facets,
            result,
            authorize,
        )

    async def monitor() -> None:
        try:
            while True:
                await asyncio.sleep(2)
                await check()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            monitor_error.append(exc)
            cancelled.set()
            owner.cancel()

    watcher = asyncio.create_task(monitor())
    try:
        await check()
        yield ChatEvent("start", {"request_id": request_id})
        # 上游仍在冷却时，避免继续为本次问答消耗嵌入与重排额度。
        if circuit := current_chat_circuit.get():
            circuit.check_available()
        yield ChatEvent("status", {"stage": "retrieving"})
        if request.deep_search:
            async with aclosing(
                iter_deep_search(request, settings, search, check, plan)
            ) as steps:
                async for retrieved, trace in steps:
                    # 此快照也可能用于下一轮搜索词，发出记录前复核全部来源。
                    supporting_sources = list(
                        dict.fromkeys(
                            (hit.document_id, hit.generation_id)
                            for hit in retrieved.results
                        )
                    )
                    citations = make_citations(retrieved.results)
                    await check()
                    exhausted = trace["stop_reason"] in (
                        "request_budget",
                        "daily_budget",
                        "token_budget",
                        "call_budget",
                        "round_budget",
                        "tool_error",
                    )
                    if exhausted and not trace["unresolved"]:
                        trace["unresolved"] = [request.question]
                    trace["reserved_tokens"] = dict(budget.reserved)
                    yield ChatEvent("status", {"stage": "deep_search", **trace})
                    if trace["stop_reason"] == "searching":
                        yield ChatEvent(
                            "evidence",
                            {"citations": [asdict(item) for item in citations]},
                        )
            if exhausted:
                yield ChatEvent(
                    "evidence", {"citations": [asdict(item) for item in citations]}
                )
                outcome = "search_incomplete"
                await check()
                yield _stopped_answer(trace, citations)
                return
        else:
            retrieved = await search(request.retrieval_question or request.question)
        user_context: dict[str, object] = {}
        if request.reference_status is not None:
            # 词法线索与检索改写都不是已确认目标；交给同一次自然回答结合原问判断。
            user_context["reference_context"] = {
                "status": request.reference_status,
                "user_questions": list(request.reference_history),
                "retrieval_query": request.retrieval_question or request.question,
            }
        elif (
            request.retrieval_question
            and request.retrieval_question != request.question
        ):
            user_context["resolved_question"] = request.retrieval_question
        if request.memories:
            user_context["personal_preferences"] = request.memories
        if request.selected_target:
            user_context["confirmed_target"] = {
                "entity": request.selected_target,
                "attribute": request.target_attribute,
            }
        source_dependencies = [
            SourceDependency(document_id=document, generation_id=generation)
            for document, generation in request.clarification_sources
        ]
        prepared = prepare_context(
            retrieved.results,
            request.question,
            settings,
            user_context=user_context or None,
            pdf_neighbours=retrieved.pdf_neighbours,
            pdf_tables=retrieved.pdf_tables,
            table_query=request.retrieval_question,
            candidate_order_strategy=candidate_order_strategy,
        )
        rerank_status, rerank_usage = retrieved.rerank_status, retrieved.rerank_usage
        context_tokens = prepared.diagnostics["input_tokens_estimate"]
        citations = prepared.citations
        retrieval_ms = round((time.monotonic() - started) * 1000)
        await check()
        yield ChatEvent(
            "evidence",
            {
                "citations": [asdict(item) for item in citations],
                "rerank_status": retrieved.rerank_status,
            },
        )
        # 潜在指代即使未命中证据，也可能需要询问具体对象；不增加前置模型步骤。
        if not citations and request.reference_status is None:
            outcome = "insufficient_evidence"
            yield ChatEvent(
                "done",
                {
                    "status": outcome,
                    "answer": "当前知识库没有可用于回答的证据。",
                    "citation_ids": [],
                    "usage": None,
                    "timings": {"retrieval_ms": retrieval_ms, "total_ms": retrieval_ms},
                },
            )
            return
        parser = AnswerParser()
        answer = ""
        yield ChatEvent("status", {"stage": "generating"})
        await check()
        if citations and (settings.target_guard_enabled or request.selected_target):

            async def authorize_target(component: str, amount: int) -> None:
                await complete_thread(partial(reserve, component, amount), cancelled)

            try:
                guarded = await answer_with_target(
                    settings,
                    request.retrieval_question or request.question,
                    citations,
                    authorize_target,
                    selected_target=request.selected_target,
                    attribute=request.target_attribute,
                )
            except DeepBudgetExceeded as exc:
                if not request.deep_search:
                    raise
                outcome = "search_incomplete"
                trace.update(stop_reason=exc.reason, unresolved=[request.question])
                await check()
                yield ChatEvent("status", {"stage": "deep_search", **trace})
                yield _stopped_answer(trace, citations)
                return
            target_usage = guarded.usage
            target_route = guarded.status
            target_reason = guarded.unsupported_reason
            await check()
            if guarded.status != "unsupported":
                outcome, answer, usage = guarded.status, guarded.answer, guarded.usage
                valid = validate_citations(answer, citations)
                yield ChatEvent("delta", {"text": answer})
                yield ChatEvent(
                    "done",
                    {
                        "status": outcome,
                        "answer": answer,
                        "citation_ids": valid.valid_ids,
                        "usage": usage,
                        "target_guard": (
                            "attribute_unresolved"
                            if outcome == "insufficient_evidence"
                            else "validated_structure"
                        ),
                        "context": prepared.diagnostics,
                        "reserved_tokens": dict(budget.reserved),
                        "timings": {
                            "retrieval_ms": retrieval_ms,
                            "total_ms": round((time.monotonic() - started) * 1000),
                        },
                        **(
                            {
                                "target_context": guarded.target_context.model_copy(
                                    update={"source_dependencies": source_dependencies}
                                ).model_dump(mode="json")
                            }
                            if guarded.target_context
                            else {}
                        ),
                    },
                )
                return
        amount = model_reservation(prepared.messages, settings.llm_max_output_tokens)
        try:
            await complete_thread(partial(reserve, "answer", amount), cancelled)
        except DeepBudgetExceeded as exc:
            if not request.deep_search:
                raise
            outcome = "search_incomplete"
            trace.update(stop_reason=exc.reason, unresolved=[request.question])
            await check()
            yield ChatEvent("status", {"stage": "deep_search", **trace})
            yield _stopped_answer(trace, citations)
            return
        async with ChatModelClient(settings) as model:
            async with aclosing(model.stream(prepared.messages)) as stream:
                async for chunk in stream:
                    text = parser.feed(chunk.text)
                    if chunk.usage is not None:
                        usage = chunk.usage
                    if text:
                        if first_text_ms is None:
                            first_text_ms = round((time.monotonic() - started) * 1000)
                        answer += text
                        if (
                            parser.clarification is None
                            and parser.incomplete_clarification is None
                        ):
                            yield ChatEvent("delta", {"text": text})
        tail = parser.finish()
        if parser.status is None or (
            not (answer + tail).strip() and parser.clarification is None
        ):
            raise AnswerProtocolError("回答缺少状态或正文")
        await check()
        # 两种回答格式统一在正文结束后补齐显式选中的引用，不猜测未选中的证据。
        suffix = tail + "".join(
            f" {label}" for label in parser.sources if label not in answer
        )
        if suffix:
            answer += suffix
            if parser.clarification is None and parser.incomplete_clarification is None:
                yield ChatEvent("delta", {"text": suffix})
        validation = validate_citations(answer, citations)
        outcome = parser.status
        target_context = None
        metadata = parser.clarification or parser.incomplete_clarification
        if metadata is not None:
            try:
                metadata.validate_sources(
                    [
                        request.question,
                        *(
                            [request.retrieval_question]
                            if request.selected_target and request.retrieval_question
                            else []
                        ),
                        *(
                            request.reference_history
                            if request.reference_status
                            else ()
                        ),
                        *(c.text for c in citations),
                    ]
                )
            except ValueError:
                raise AnswerProtocolError("澄清候选缺少本轮来源") from None
        if parser.incomplete_clarification is not None:
            if validation.invalid_ids:
                raise AnswerProtocolError("澄清正文引用无效")
            # 保留具体的补问和引用，只去掉无法支持编号选择的元数据。
            clarification_recovery = "insufficient_candidates"
        elif parser.clarification is not None:
            if not answer.strip():
                # 完整且有来源的选项足以生成正文；其他缺正文响应仍是协议错误。
                clarification_recovery = "metadata_only"
            target_context = QuestionContext(
                question=request.retrieval_question or request.question,
                source_dependencies=source_dependencies,
                **parser.clarification.model_dump(),
            )
            # 选择序号始终由程序渲染，不能与模型正文中的排序不同。
            answer = target_context.notice()
            if not validation.invalid_ids:
                validation = validate_citations(answer, citations)
        if validation.invalid_ids or (
            outcome in ("answered", "conflicting_evidence") and not validation.valid_ids
        ):
            outcome = "citation_invalid"
        yield ChatEvent(
            "done",
            {
                "status": outcome,
                "answer": answer,
                "citation_ids": validation.valid_ids,
                "usage": usage,
                "target_usage": target_usage,
                **(
                    {"clarification_recovery": clarification_recovery}
                    if clarification_recovery
                    else {}
                ),
                **(
                    {
                        "target_guard": "unsupported",
                        "target_guard_reason": target_reason,
                    }
                    if target_route == "unsupported"
                    else {}
                ),
                "rerank_status": retrieved.rerank_status,
                "rerank_usage": retrieved.rerank_usage,
                "context": prepared.diagnostics,
                **(
                    {"target_context": target_context.model_dump(mode="json")}
                    if target_context
                    else {}
                ),
                "reserved_tokens": dict(budget.reserved),
                "timings": {
                    "retrieval_ms": retrieval_ms,
                    "first_text_ms": first_text_ms,
                    "total_ms": round((time.monotonic() - started) * 1000),
                },
            },
        )
    except asyncio.CancelledError:
        outcome = "cancelled"
        if monitor_error:
            raise monitor_error[0] from None
        raise
    finally:
        cancelled.set()
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
        logger.info(
            json.dumps(
                {
                    "event": "chat_finished",
                    "request_id": request_id,
                    "status": outcome,
                    "model": settings.llm_model,
                    "prompt_version": PROMPT_VERSION,
                    "evidence_count": len(citations),
                    "retrieval_ms": retrieval_ms,
                    "first_text_ms": first_text_ms,
                    "total_ms": round((time.monotonic() - started) * 1000),
                    "usage": usage,
                    "target_usage": target_usage,
                    **(
                        {"clarification_recovery": clarification_recovery}
                        if clarification_recovery
                        else {}
                    ),
                    "cost": "unknown",
                    "deep_search": request.deep_search,
                    "stop_reason": trace.get("stop_reason"),
                    "tool_calls": trace.get("tool_calls"),
                    "reserved_tokens": budget.reserved,
                    "planner_usage": trace.get("planner_usage"),
                    "rerank_status": rerank_status,
                    "rerank_usage": rerank_usage,
                    "input_tokens_estimate": context_tokens,
                }
            )
        )
