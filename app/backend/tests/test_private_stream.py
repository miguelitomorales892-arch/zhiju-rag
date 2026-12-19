"""私有轮次继承既有 SSE 顺序，关闭时取消只收尾一次。"""

import asyncio
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import create_engine

from zhiju.chat import private_store, turns
from zhiju.chat.clarification import QuestionContext
from zhiju.chat.types import ChatRequest
from zhiju.core.errors import NotFoundError
from zhiju.settings import Settings


@pytest.mark.parametrize("reply", ["3", "2"])
def test_pending_source_is_rechecked_before_reuse(
    monkeypatch: pytest.MonkeyPatch, reply: str
) -> None:
    source = (uuid4(), uuid4())
    pending = QuestionContext(
        question="A 或 B 的包装？", attribute="包装", options=["A", "B"]
    )
    claim = private_store.PreparedTurn(
        uuid4(),
        [],
        [],
        False,
        None,
        pending_target=pending,
        pending_citations=[
            {"document_id": str(source[0]), "generation_id": str(source[1])}
        ],
    )

    def check(*args: object) -> None:
        if len(args) > 4 and args[4]:
            raise NotFoundError("来源已删除")

    monkeypatch.setattr(turns, "validate_access", check)
    monkeypatch.setattr(private_store, "begin_turn", Mock(return_value=claim))
    monkeypatch.setattr(private_store, "validate_turn", Mock())
    monkeypatch.setattr(private_store, "finish_turn", Mock())
    monkeypatch.setattr(
        turns,
        "stream_answer",
        Mock(side_effect=AssertionError("已失效澄清不可发起检索或模型")),
    )

    async def run() -> None:
        engine = create_engine("sqlite://")
        events = []
        try:
            with pytest.raises(NotFoundError):
                async for event in turns.stream_task(
                    engine,
                    Settings(_env_file=None),
                    uuid4(),
                    SecretStr("token"),
                    ChatRequest(reply, [uuid4()], conversation_id=uuid4()),
                ):
                    events.append(event)
            assert not any(
                event.event in ("evidence", "delta", "done") for event in events
            )
        finally:
            engine.dispose()

    asyncio.run(run())


def test_private_notice_starts_before_diagnostics_and_closes_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claim = private_store.PreparedTurn(uuid4(), [], [], False, "已记住。")
    monkeypatch.setattr(turns, "validate_access", Mock())
    monkeypatch.setattr(private_store, "begin_turn", Mock(return_value=claim))
    monkeypatch.setattr(private_store, "validate_turn", Mock())
    finish = Mock()
    monkeypatch.setattr(private_store, "finish_turn", finish)

    async def run() -> None:
        engine = create_engine("sqlite://")
        source = turns.stream_task(
            engine,
            Settings(_env_file=None),
            uuid4(),
            SecretStr("test"),
            ChatRequest("记住这个", [uuid4()], conversation_id=uuid4()),
        )
        try:
            assert (await anext(source)).event == "start"
            assert (await anext(source)).data["stage"] == "resolving"
        finally:
            await source.aclose()
            engine.dispose()
        assert finish.call_count == 1 and finish.call_args.args[4] == "cancelled"

    asyncio.run(run())


def test_explicit_negation_does_not_trigger_scope_summary() -> None:
    assert not turns.asks_for_full_summary("不要总结全部资料，只告诉我超时设置。")
    assert turns.asks_for_full_summary("请总结全部资料。")


def test_cancel_waits_for_pending_private_access_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from threading import Event

    from zhiju.chat.runtime import ChatRuntime

    entered, release = Event(), Event()

    def check(*args: object) -> None:
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(turns, "validate_access", check)

    async def run() -> None:
        engine = create_engine("sqlite://")
        actor = uuid4()
        runtime = ChatRuntime()
        job = runtime.start(
            actor,
            turns.stream_task(
                engine,
                Settings(_env_file=None),
                actor,
                SecretStr("test"),
                ChatRequest("test", [uuid4()], conversation_id=uuid4()),
            ),
        )
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            job.cancel()
            await asyncio.sleep(0.03)
            assert runtime.active_count == 1 and not job.task.done()
        finally:
            release.set()
            await job.task
            engine.dispose()
        assert runtime.active_count == 0

    asyncio.run(run())
