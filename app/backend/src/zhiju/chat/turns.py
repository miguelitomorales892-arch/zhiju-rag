"""会话轮次的领取、检索改写、任务分派和终态保存。"""

import asyncio
import re
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing, suppress
from dataclasses import replace
from functools import partial
from threading import Event
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import Engine

from zhiju.chat import private_store
from zhiju.chat.clarification import QuestionContext, resolve_selection
from zhiju.chat.followups import is_correction, resolve_question
from zhiju.chat.memory_policy import memory_recall
from zhiju.chat.scoped import stream_scoped
from zhiju.chat.service import complete_thread, stream_answer, validate_access
from zhiju.chat.types import ChatEvent, ChatRequest
from zhiju.core.errors import ConflictError, NotFoundError
from zhiju.settings import Settings

_ALL_MATERIAL = re.compile(
    r"(?:总结|概括|汇总|摘要|综述|梳理).{0,10}(?:全[部库]|所有|整个|整库)|(?:全部|所有|整个|全库|整库).{0,10}(?:总结|概括|汇总|摘要)|summari[sz]e (?:all|the entire|the whole)",
    re.I,
)


def asks_for_full_summary(question: str) -> bool:
    """覆盖性请求必须先由用户选定可核对的资料范围。"""
    for match in _ALL_MATERIAL.finditer(question):
        if not re.search(
            r"(?:不要|无需|别|不必|不需要|do not|don.t)\s*$",
            question[: match.start()],
            re.I,
        ):
            return True
    return False


def _scope(request: ChatRequest) -> dict[str, object]:
    return {
        "knowledge_base_ids": sorted(str(key) for key in request.knowledge_base_ids),
        "options": request.options.model_dump(mode="json") if request.options else {},
        "task": request.task,
        **({"deep_search": True} if request.deep_search else {}),
        "generation_ids": [str(key) for key in request.generation_ids],
        "product_versions": [],
    }


async def _notice(
    status: str,
    answer: str,
    target: QuestionContext | None = None,
    citations: list[dict[str, object]] | None = None,
) -> AsyncGenerator[ChatEvent]:
    yield ChatEvent("start", {"request_id": str(uuid4())})
    if citations:
        yield ChatEvent("evidence", {"citations": citations})
    yield ChatEvent(
        "done",
        {
            "status": status,
            "answer": answer,
            "citation_ids": [],
            "usage": None,
            **({"target_context": target.model_dump(mode="json")} if target else {}),
        },
    )


async def _db[T](operation: Callable[[], T]) -> T:
    """存储线程结束后才释放生成配额，断连及重复取消都必须等待。"""
    return await complete_thread(operation, Event())


async def _claim(
    engine: Engine, actor_id: UUID, conversation_id: UUID, request: ChatRequest
) -> private_store.PreparedTurn:
    """断连不能取消已经在数据库线程中开始的事务；取回领取结果并标记取消。"""
    operation = asyncio.create_task(
        asyncio.to_thread(
            private_store.begin_turn,
            engine,
            actor_id,
            conversation_id,
            request.question,
            _scope(request),
        )
    )
    try:
        return await asyncio.shield(operation)
    except asyncio.CancelledError:
        while not operation.done():
            with suppress(asyncio.CancelledError):
                await asyncio.shield(operation)
        if not operation.cancelled() and operation.exception() is None:
            await _db(
                partial(
                    private_store.finish_turn,
                    engine,
                    actor_id,
                    operation.result().id,
                    request.question,
                    "cancelled",
                    "",
                    [],
                )
            )
        raise


async def stream_task(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    token: SecretStr,
    request: ChatRequest,
) -> AsyncGenerator[ChatEvent]:
    """先保存已完成的私有轮次，再发 done；失败和取消均不会保存不完整的答案。"""
    turn: private_store.PreparedTurn | None = None
    query = request.question
    stored = False
    failure_status = "failed"
    evidence: list[dict[str, object]] = []
    try:
        await _db(partial(validate_access, engine, actor_id, token, []))
        if request.conversation_id is not None:
            turn = await _claim(engine, actor_id, request.conversation_id, request)
        # 普通检索与范围任务分开；对文档版本的显式选择已经消除了范围歧义。
        clarification_history = (
            turn.clarification_history
            if turn and (not turn.pending_target or is_correction(request.question))
            else None
        )
        resolved = (
            resolve_question(
                query,
                turn.history if turn else [],
                turn.scope_changed if turn else False,
                clarification_history=clarification_history,
                history_is_chain=turn.history_is_chain if turn else False,
                source_topic=turn.source_topic if turn else False,
            )
            if request.task == "qa"
            else None
        )
        query = resolved.query if resolved else query
        selection = (
            resolve_selection(request.question, turn.pending_target)
            if turn
            and turn.pending_target
            and request.task == "qa"
            and not turn.scope_changed
            else None
        )
        if selection is not None:
            query = selection.query() if selection.selected else selection.question
        clarification_sources: tuple[tuple[UUID, UUID], ...] = ()
        if turn and selection is not None:
            clarification_sources = tuple(
                dict.fromkeys(
                    [
                        (
                            UUID(str(item["document_id"])),
                            UUID(str(item["generation_id"])),
                        )
                        for item in turn.pending_citations
                    ]
                    + turn.pending_sources
                )
            )
        elif turn and resolved:
            # 历史原问只用于解释对象，但依赖的来源仍须在生成和续选时保持可见。
            clarification_sources = tuple(
                dict.fromkeys(
                    source
                    for question in resolved.reference_history
                    for source in turn.history_sources.get(question, [])
                )
            )
            if resolved.reference_history and clarification_history is not None:
                clarification_sources = tuple(
                    dict.fromkeys([*clarification_sources, *turn.clarification_sources])
                )
        if clarification_sources:
            await _db(
                partial(
                    validate_access, engine, actor_id, token, [], clarification_sources
                )
            )
        source: AsyncIterator[ChatEvent]
        if turn and turn.memory_notice:
            source = _notice("memory_notice", turn.memory_notice)
        elif selection is not None and selection.selected is None:
            source = _notice(
                "needs_clarification",
                selection.notice(),
                selection,
                turn.pending_citations if turn else [],
            )
        elif request.task != "qa":
            source = stream_scoped(
                engine,
                actor_id,
                token,
                request.task,
                request.knowledge_base_ids,
                request.generation_ids,
                request.question,
            )
        elif asks_for_full_summary(request.question):
            source = _notice(
                "needs_clarification",
                "请切换到范围摘要并勾选要概括的文档版本。普通检索只覆盖命中片段。",
            )
        elif turn and memory_recall(request.question):
            source = _notice(
                "personal_memory",
                "当前相关的个人记忆（最多三条）：\n"
                + "\n".join("- " + item for item in turn.memories)
                if turn.memories
                else "当前没有匹配的个人记忆。你可以在个人记忆面板查看或补充。",
            )
        else:
            source = stream_answer(
                engine,
                settings,
                actor_id,
                token,
                replace(
                    request,
                    retrieval_question=query,
                    memories=tuple(turn.memories) if turn else (),
                    turn_id=turn.id if turn else None,
                    selected_target=selection.selected if selection else None,
                    target_attribute=selection.attribute if selection else None,
                    clarification_sources=clarification_sources,
                    reference_status=(
                        resolved.reference_status
                        if resolved and not selection
                        else None
                    ),
                    reference_history=(
                        resolved.reference_history if resolved and not selection else ()
                    ),
                ),
            )
        if not isinstance(source, AsyncGenerator):
            raise TypeError("问答事件源必须可关闭")
        async with aclosing(source):
            async for event in source:
                if turn and event.event in ("evidence", "done"):
                    await _db(
                        partial(
                            validate_access,
                            engine,
                            actor_id,
                            token,
                            [],
                            clarification_sources,
                        )
                    )
                    await _db(
                        partial(private_store.validate_turn, engine, actor_id, turn.id)
                    )
                if event.event == "evidence":
                    items = event.data.get("citations")
                    if isinstance(items, list):
                        evidence = [
                            dict(item) for item in items if isinstance(item, dict)
                        ]
                if turn and event.event == "done":
                    metadata = event.data.get("target_context")
                    target_data: dict[str, object] | None
                    if metadata is not None:
                        target_data = QuestionContext.model_validate(
                            metadata
                        ).model_dump(mode="json")
                    else:
                        target_data = (
                            selection.model_dump(mode="json")
                            if selection and selection.selected
                            else None
                        )
                    # 提交后轮次不再是 running，先结束生成心跳，避免它误取消 done 的交付。
                    await source.aclose()
                    await _db(
                        partial(
                            private_store.finish_turn,
                            engine,
                            actor_id,
                            turn.id,
                            query,
                            str(event.data["status"]),
                            str(event.data["answer"]),
                            evidence,
                            target_data,
                            source_dependencies=clarification_sources,
                        ),
                    )
                    stored = True
                yield event
                if turn and event.event == "start":
                    yield ChatEvent(
                        "status",
                        {
                            "stage": "resolving",
                            "original_question": request.question,
                            "retrieval_question": query,
                            "scope_changed": turn.scope_changed,
                            "memory_count": len(turn.memories),
                            "turn_id": str(turn.id),
                        },
                    )
    except asyncio.CancelledError, GeneratorExit:
        failure_status = "cancelled"
        raise
    finally:
        if turn and not stored:
            # 删除整个会话会级联删除该轮，此时不存在的轮次已经收尾。
            with suppress(NotFoundError, ConflictError):
                await _db(
                    partial(
                        private_store.finish_turn,
                        engine,
                        actor_id,
                        turn.id,
                        query,
                        failure_status,
                        "",
                        [],
                    )
                )
