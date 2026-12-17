"""保留可排障的事件元数据，不保留临时问答正文。"""

import asyncio
import logging
import time
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from threading import Event
from uuid import UUID

from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session

from zhiju.chat.service import PROMPT_VERSION, complete_thread
from zhiju.chat.types import ChatEvent, current_termination
from zhiju.db.models import ConversationTurn, ExecutionTrace
from zhiju.model_gateway.configuration import config_version
from zhiju.settings import Settings

logger = logging.getLogger("zhiju.chat")


def persist_trace(
    engine: Engine,
    actor_id: UUID,
    trace_id: UUID,
    turn_id: UUID | None,
    details: dict[str, object],
) -> None:
    """会话可能已删除，关联不存在时不重新保存它的运行记录。"""
    with Session(engine) as session, session.begin():
        if (
            turn_id is not None
            and session.get(ConversationTurn, turn_id, with_for_update={"read": True})
            is None
        ):
            # 删除轮次可能早于关联事件，移除尚未关联的预创建记录及其反馈。
            session.execute(
                delete(ExecutionTrace).where(
                    ExecutionTrace.id == trace_id, ExecutionTrace.owner_id == actor_id
                )
            )
            return
        row = session.get(ExecutionTrace, trace_id)
        if row is None:
            session.add(
                ExecutionTrace(
                    id=trace_id, owner_id=actor_id, turn_id=turn_id, details=details
                )
            )
        else:
            row.details, row.turn_id = details, turn_id


async def observe_answer(
    engine: Engine,
    settings: Settings,
    actor_id: UUID,
    trace_id: UUID,
    source: AsyncIterator[ChatEvent],
) -> AsyncGenerator[ChatEvent]:
    """只白名单收集统计；终态落库后才发给客户端，异常仍交运行器转换。"""
    if not isinstance(source, AsyncGenerator):
        raise TypeError("事件源必须可关闭")
    started = time.monotonic()
    stage_started = started
    stage_times: dict[str, int] = {}
    turn_id: UUID | None = None
    details: dict[str, object] = {
        "status": "running",
        "stage": "starting",
        "config_version": config_version(settings),
        "model": settings.llm_model,
        "embedding_model": settings.embedding_model,
        "rerank_model": settings.rerank_model if settings.rerank_enabled else None,
        "prompt_version": PROMPT_VERSION,
        "usage": None,
        "cost": "unknown",
        "currency": None,
        "price_source": None,
        "price_date": None,
        "generation_ids": [],
        "evidence_count": 0,
    }

    async def save() -> None:
        details["total_ms"] = round((time.monotonic() - started) * 1000)
        details["stage_ms"] = {
            **stage_times,
            str(details["stage"]): round((time.monotonic() - stage_started) * 1000),
        }
        await complete_thread(
            lambda: persist_trace(engine, actor_id, trace_id, turn_id, dict(details)),
            Event(),
        )

    finished = False
    try:
        await save()
        async with aclosing(source):
            async for event in source:
                if event.event == "start":
                    event = ChatEvent(
                        "start",
                        {
                            **event.data,
                            "request_id": str(trace_id),
                            "config_version": details["config_version"],
                        },
                    )
                elif event.event == "status":
                    stage = event.data.get("stage")
                    if (
                        isinstance(stage, str)
                        and stage
                        in ("resolving", "retrieving", "deep_search", "generating")
                        and stage != details["stage"]
                    ):
                        stage_times[str(details["stage"])] = round(
                            (time.monotonic() - stage_started) * 1000
                        )
                        stage_started = time.monotonic()
                        details["stage"] = stage
                    if event.data.get("turn_id"):
                        turn_id = UUID(str(event.data["turn_id"]))
                        await save()
                elif event.event == "evidence":
                    citations = event.data.get("citations")
                    if isinstance(citations, list):
                        details["evidence_count"] = len(citations)
                        details["generation_ids"] = sorted(
                            {
                                str(row["generation_id"])
                                for row in citations
                                if isinstance(row, dict) and "generation_id" in row
                            }
                        )
                elif event.event == "done":
                    details["status"] = str(event.data.get("status", "completed"))
                    for key in ("usage", "rerank_usage"):
                        value = event.data.get(key)
                        if isinstance(value, dict):
                            details[key] = {
                                name: count
                                for name, count in value.items()
                                if name
                                in (
                                    "input_tokens",
                                    "output_tokens",
                                    "total_tokens",
                                    "prompt_tokens",
                                )
                                and type(count) is int
                                and count >= 0
                            }
                    await save()
                    finished = True
                    event = ChatEvent("done", {**event.data, "execution": details})
                yield event
    except asyncio.CancelledError, GeneratorExit:
        termination = current_termination.get()
        reason = termination.reason if termination else None
        if reason in ("model_timeout", "deep_timeout"):
            details["status"] = "timed_out"
            details["error_code"] = reason
        elif not finished:
            details["status"] = "cancelled"
        raise
    except Exception as error:
        details["status"] = "failed"
        details["error_type"] = type(error).__name__
        code = getattr(error, "code", None)
        if code in (
            "credentials",
            "payment_required",
            "circuit_open",
            "rate_limited",
            "unsupported",
            "timeout",
            "invalid_response",
            "unavailable",
            "target_extraction_failed",
            "target_plan_invalid",
            "target_mismatch",
        ):
            details["error_code"] = code
            if code == "timeout":
                details["status"] = "timed_out"
        raise
    finally:
        if not finished or details["status"] == "timed_out":
            await save()
        logger.info(
            "execution trace_id=%s status=%s stage=%s config=%s total_ms=%s",
            trace_id,
            details["status"],
            details["stage"],
            details["config_version"],
            details.get("total_ms"),
        )
