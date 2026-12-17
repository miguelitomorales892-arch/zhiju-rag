import asyncio
from collections.abc import AsyncGenerator
from threading import Event
from uuid import uuid4

import pytest

from zhiju.chat.runtime import ChatRuntime
from zhiju.chat.service import complete_thread
from zhiju.chat.types import ChatEvent
from zhiju.core.errors import RateLimitError


def test_configured_five_global_slots_keep_per_account_limit() -> None:
    async def run() -> None:
        runtime = ChatRuntime(max_concurrent=5)
        release = asyncio.Event()

        async def source() -> AsyncGenerator[ChatEvent]:
            await release.wait()
            yield ChatEvent("done", {})

        actors = [uuid4() for _ in range(5)]
        jobs = [runtime.start(actor, source()) for actor in actors]
        try:
            assert runtime.active_count == 5
            for actor, reason in ((actors[0], "当前账号"), (uuid4(), "服务繁忙")):
                pending = source()
                try:
                    with pytest.raises(RateLimitError, match=reason):
                        runtime.start(actor, pending)
                finally:
                    await pending.aclose()
        finally:
            release.set()
            await asyncio.gather(*(job.task for job in jobs))
            await runtime.close()

    asyncio.run(run())


def test_cancelled_thread_keeps_slot_until_external_work_finishes() -> None:
    async def run() -> None:
        runtime = ChatRuntime()
        started, release, cancelled = Event(), Event(), Event()
        actor = uuid4()

        def external() -> None:
            started.set()
            assert release.wait(5)

        async def source() -> AsyncGenerator[ChatEvent]:
            await complete_thread(external, cancelled)
            yield ChatEvent("done", {})

        job = runtime.start(actor, source())
        await asyncio.to_thread(started.wait, 2)
        job.cancel()
        await asyncio.sleep(0.01)
        pending = source()
        try:
            with pytest.raises(RateLimitError):
                runtime.start(actor, pending)
        finally:
            await pending.aclose()
        assert runtime.active_count == 1
        release.set()
        await job.task
        assert runtime.active_count == 0
        await runtime.close()

    asyncio.run(run())


def test_stream_error_is_terminal_and_not_success() -> None:
    async def source() -> AsyncGenerator[ChatEvent]:
        yield ChatEvent("start", {"request_id": "public"})
        yield ChatEvent("delta", {"text": "部分"})
        raise ValueError("private-token-and-document")

    async def run() -> None:
        runtime = ChatRuntime()
        job = runtime.start(uuid4(), source())
        events = [event async for event in job.events()]
        assert [event.event for event in events] == ["start", "delta", "error"]
        assert events[-1].data["partial"] is True
        assert "private" not in str(events[-1].data)
        await runtime.close()

    asyncio.run(run())


def test_repeated_cancellation_keeps_actual_work_accounted_for() -> None:
    async def run() -> None:
        runtime = ChatRuntime()
        started, release, cancelled = Event(), Event(), Event()

        def external() -> None:
            started.set()
            assert release.wait(5)

        async def source() -> AsyncGenerator[ChatEvent]:
            await complete_thread(external, cancelled)
            yield ChatEvent("done", {})

        job = runtime.start(uuid4(), source())
        try:
            assert await asyncio.to_thread(started.wait, 2)
            # 权限监视器和浏览器断连可能先后取消同一任务。
            job.task.cancel()
            await asyncio.sleep(0.01)
            job.cancel()
            await asyncio.sleep(0.01)
            assert cancelled.is_set()
            assert not job.task.done()
            assert runtime.active_count == 1
        finally:
            release.set()
            await runtime.close()

    asyncio.run(run())


def test_global_limit_holds_all_cancelled_threads_until_they_exit() -> None:
    async def run() -> None:
        runtime = ChatRuntime()
        release = Event()
        starts = [Event() for _ in range(4)]

        async def source(started: Event) -> AsyncGenerator[ChatEvent]:
            def external() -> None:
                started.set()
                assert release.wait(5)

            await complete_thread(external, Event())
            yield ChatEvent("done", {})

        jobs = [runtime.start(uuid4(), source(started)) for started in starts]
        try:
            for started in starts:
                assert await asyncio.to_thread(started.wait, 2)
            for job in jobs:
                job.cancel()
            await asyncio.sleep(0.01)
            rejected = source(Event())
            try:
                with pytest.raises(RateLimitError):
                    runtime.start(uuid4(), rejected)
            finally:
                await rejected.aclose()
            assert runtime.active_count == 4
        finally:
            release.set()
            await runtime.close()
        assert runtime.active_count == 0

    asyncio.run(run())


def test_cancel_before_task_starts_never_runs_source_or_leaks_slot() -> None:
    async def run() -> None:
        runtime = ChatRuntime()
        called = False

        async def source() -> AsyncGenerator[ChatEvent]:
            nonlocal called
            called = True
            yield ChatEvent("done", {})

        job = runtime.start(uuid4(), source())
        job.cancel()
        await runtime.close()
        assert not called
        assert runtime.active_count == 0

    asyncio.run(run())


def test_full_queue_timeout_closes_source_and_sends_one_error() -> None:
    async def run() -> None:
        runtime = ChatRuntime(model_timeout_seconds=0.05)
        closed = asyncio.Event()

        async def source() -> AsyncGenerator[ChatEvent]:
            try:
                yield ChatEvent("status", {"stage": "generating"})
                # 模拟适配器跨 yield 的内层超时；外层必须先终止并关闭它。
                async with asyncio.timeout(0.06):
                    for _ in range(30):
                        yield ChatEvent("delta", {"text": "部分"})
            finally:
                closed.set()

        job = runtime.start(uuid4(), source())
        try:
            await asyncio.wait_for(closed.wait(), timeout=1)
            events = [event async for event in job.events()]
            assert events[-1].event == "error"
            assert events[-1].data["code"] == "model_timeout"
            assert sum(event.event == "error" for event in events) == 1
            assert not any(event.event == "done" for event in events)
        finally:
            await runtime.close()

    asyncio.run(run())


def test_cleanup_failure_does_not_emit_a_second_terminal_event() -> None:
    async def source() -> AsyncGenerator[ChatEvent]:
        yield ChatEvent("done", {"status": "answered"})
        raise RuntimeError("cleanup failed")

    async def run() -> None:
        runtime = ChatRuntime()
        job = runtime.start(uuid4(), source())
        events = [event async for event in job.events()]
        assert [event.event for event in events] == ["done"]
        await runtime.close()

    asyncio.run(run())


def test_upstream_timeout_preserves_machine_readable_reason() -> None:
    from zhiju.model_gateway.chat import ChatModelError

    async def run() -> None:
        runtime = ChatRuntime()

        async def source() -> AsyncGenerator[ChatEvent]:
            yield ChatEvent("status", {"stage": "generating"})
            raise ChatModelError("模型服务超时", "timeout")

        job = runtime.start(uuid4(), source())
        events = [event async for event in job.events()]
        assert events[-1].data["code"] == "model_timeout"
        await runtime.close()

    asyncio.run(run())


def test_embedding_timeout_is_not_a_generic_generation_failure() -> None:
    from zhiju.model_gateway.embeddings import EmbeddingError

    async def run() -> None:
        runtime = ChatRuntime()

        async def source() -> AsyncGenerator[ChatEvent]:
            yield ChatEvent("status", {"stage": "retrieving"})
            raise EmbeddingError("嵌入服务超时", "timeout")

        job = runtime.start(uuid4(), source())
        events = [event async for event in job.events()]
        assert events[-1].data["code"] == "retrieval_timeout"
        await runtime.close()

    asyncio.run(run())
