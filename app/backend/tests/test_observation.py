"""可复盘失败阶段，且元数据不会带出正文。"""

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from zhiju.chat import observation
from zhiju.chat.types import ChatEvent
from zhiju.model_gateway.chat import ChatModelError
from zhiju.settings import Settings


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code",
    [
        "target_extraction_failed",
        "target_plan_invalid",
        "target_mismatch",
        "payment_required",
        "rate_limited",
        "circuit_open",
    ],
)
async def test_model_failure_keeps_its_code_through_trace_and_sse(
    monkeypatch: pytest.MonkeyPatch,
    code: str,
) -> None:
    from zhiju.chat.runtime import ChatRuntime

    records: list[dict[str, object]] = []
    monkeypatch.setattr(
        observation, "persist_trace", lambda *args: records.append(args[-1])
    )

    async def source() -> AsyncIterator[ChatEvent]:
        yield ChatEvent("status", {"stage": "generating"})
        raise ChatModelError("未能完成目标提取", code)

    engine = create_engine("sqlite://")
    runtime = ChatRuntime()
    actor = uuid4()
    try:
        job = runtime.start(
            actor,
            observation.observe_answer(
                engine,
                Settings(_env_file=None),
                actor,
                uuid4(),
                source(),
            ),
        )
        events = [event async for event in job.events()]
        assert events[-1].event == "error" and events[-1].data["code"] == code
        assert not any(event.event == "done" for event in events)
        assert records[-1]["status"] == "failed" and records[-1]["error_code"] == code
    finally:
        await runtime.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_trace_records_failed_stage_without_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records: list[dict[str, object]] = []
    monkeypatch.setattr(
        observation, "persist_trace", lambda *args: records.append(args[-1])
    )

    async def source() -> AsyncIterator[ChatEvent]:
        yield ChatEvent("start", {"request_id": "internal"})
        yield ChatEvent(
            "status", {"stage": "retrieving", "original_question": "PRIVATE"}
        )
        raise RuntimeError("PRIVATE credential")

    with pytest.raises(RuntimeError):
        async for _ in observation.observe_answer(
            create_engine("sqlite://"),
            Settings(_env_file=None),
            uuid4(),
            uuid4(),
            source(),
        ):
            pass
    assert records[-1]["stage"] == "retrieving"
    assert records[-1]["status"] == "failed"
    assert records[-1]["usage"] is None and records[-1]["cost"] == "unknown"
    assert "PRIVATE" not in str(records)


@pytest.mark.asyncio
async def test_trace_cancellation_is_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from contextlib import aclosing

    records: list[dict[str, object]] = []
    monkeypatch.setattr(
        observation, "persist_trace", lambda *args: records.append(args[-1])
    )

    async def source() -> AsyncIterator[ChatEvent]:
        yield ChatEvent("start", {"request_id": "internal"})
        await asyncio.Event().wait()

    async with aclosing(
        observation.observe_answer(
            create_engine("sqlite://"),
            Settings(_env_file=None),
            uuid4(),
            uuid4(),
            source(),
        )
    ) as stream:
        await anext(stream)
    assert records[-1]["status"] == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("deep", [False, True])
async def test_server_timeout_is_not_user_cancel(
    monkeypatch: pytest.MonkeyPatch, deep: bool
) -> None:
    import asyncio

    from zhiju.chat.runtime import ChatRuntime

    records: list[dict[str, object]] = []
    monkeypatch.setattr(
        observation, "persist_trace", lambda *args: records.append(args[-1])
    )

    async def source() -> AsyncIterator[ChatEvent]:
        yield ChatEvent("start", {"request_id": "internal"})
        yield ChatEvent("status", {"stage": "generating"})
        await asyncio.Event().wait()

    runtime = ChatRuntime(0.02)
    actor = uuid4()
    job = runtime.start(
        actor,
        observation.observe_answer(
            create_engine("sqlite://"),
            Settings(_env_file=None),
            actor,
            uuid4(),
            source(),
        ),
        total_timeout_seconds=0.02 if deep else None,
    )
    events = [event async for event in job.events()]
    await runtime.close()
    assert events[-1].event == "error"
    assert records[-1]["status"] == "timed_out"
    assert records[-1]["error_code"] == ("deep_timeout" if deep else "model_timeout")
