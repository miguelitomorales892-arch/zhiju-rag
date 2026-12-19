import asyncio
import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from pydantic import SecretStr

from zhiju.api.dependencies import RuntimeSettings
from zhiju.chat.runtime import ChatRuntime
from zhiju.chat.types import ChatEvent
from zhiju.main import create_app
from zhiju.model_gateway.chat import (
    ChatCircuit,
    ChatModelClient,
    ChatModelError,
    current_chat_circuit,
)
from zhiju.settings import Settings


def chat_settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://model.example",
        llm_api_key=SecretStr("private-key"),
        llm_model="deepseek-flash",
    )


def frame(delta: dict[str, object], finish: str | None = None) -> str:
    return (
        "data: "
        + json.dumps(
            {
                "id": "test",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "deepseek-flash",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }
        )
        + "\n\n"
    )


def test_model_pool_reuses_only_transport_until_app_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = chat_settings()
    app = create_app(settings)
    transports: list[httpx.AsyncHTTPTransport] = []

    async def respond(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        transports.append(transport)
        assert "Cookie" not in request.headers
        assert request.headers["Authorization"] == f"Bearer key-{len(transports)}"
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream", "Set-Cookie": "test=private"},
            text=frame({"content": "ok"}, "stop") + "data: [DONE]\n\n",
        )

    @app.get("/generate")
    async def generate(snapshot: RuntimeSettings) -> str:
        async with ChatModelClient(snapshot) as client:
            return "".join(
                [chunk.text async for chunk in client.stream([HumanMessage("test")])]
            )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with (
        patch(
            "zhiju.model_gateway.configuration.get_effective_settings",
            return_value=settings,
        ),
        patch.object(httpx.AsyncHTTPTransport, "aclose", autospec=True) as close,
    ):
        with TestClient(app) as client:
            for i in (1, 2):
                settings.llm_api_key = SecretStr(f"key-{i}")
                assert client.get("/generate").json() == "ok"
            assert len(transports) == 2 and transports[0] is transports[1]
            close.assert_not_awaited()
        close.assert_awaited_once_with(transports[0])


@pytest.mark.parametrize("effort", ["off", "low", "high"])
def test_model_stream_uses_langchain_and_ignores_reasoning(effort: str) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://model.example/chat/completions"
        body = json.loads(request.content)
        assert body["stream"] is True
        assert body["thinking"] == {
            "type": "disabled" if effort == "off" else "enabled"
        }
        assert body.get("reasoning_effort") == (None if effort == "off" else effort)
        assert body["model"] == "deepseek-flash"
        data = (
            frame({"reasoning_content": "private thought"})
            + frame({"content": "你"})
            + frame({"content": "好"})
            + frame({}, "stop")
            + "data: [DONE]\n\n"
        )
        return httpx.Response(
            200, text=data, headers={"content-type": "text/event-stream"}
        )

    async def run() -> None:
        async with ChatModelClient(
            chat_settings().model_copy(update={"llm_reasoning_effort": effort}),
            transport=httpx.MockTransport(respond),
        ) as client:
            chunks = [item async for item in client.stream([HumanMessage("公开测试")])]
        assert "".join(item.text for item in chunks) == "你好"

    asyncio.run(run())


@pytest.mark.parametrize("status", [401, 402, 429, 500, 302])
def test_model_errors_are_redacted_and_never_retried(status: int) -> None:
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            status,
            json={"error": {"message": "private-key private-document"}},
            headers={"location": "https://elsewhere.example"},
        )

    async def run() -> None:
        async with ChatModelClient(
            chat_settings(), transport=httpx.MockTransport(respond)
        ) as client:
            with pytest.raises(ChatModelError) as caught:
                _ = [
                    item
                    async for item in client.stream([HumanMessage("private-document")])
                ]
            assert "private" not in str(caught.value)
            if status == 402:
                assert caught.value.code == "payment_required"
                assert "余额" in str(caught.value)

    asyncio.run(run())
    assert calls == 1


def test_model_circuit_is_shared_across_requests_only_for_the_same_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = chat_settings()
    app = create_app(settings)
    calls = 0
    now = 10.0
    monkeypatch.setattr("zhiju.model_gateway.chat.monotonic", lambda: now)

    async def respond(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(402, json={"error": {"message": "private"}})
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=frame({"content": "ok"}, "stop") + "data: [DONE]\n\n",
        )

    @app.get("/generate")
    async def generate(snapshot: RuntimeSettings) -> str:
        try:
            async with ChatModelClient(snapshot) as model:
                return "".join(
                    [chunk.text async for chunk in model.stream([HumanMessage("test")])]
                )
        except ChatModelError as exc:
            return exc.code

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with (
        patch(
            "zhiju.model_gateway.configuration.get_effective_settings",
            return_value=settings,
        ),
        TestClient(app) as client,
    ):
        assert client.get("/generate").json() == "payment_required"
        assert client.get("/generate").json() == "circuit_open"
        assert calls == 1
        settings.llm_model = "other"
        assert client.get("/generate").json() == "ok"
        settings.llm_model = "deepseek-flash"
        now += 60
        assert client.get("/generate").json() == "ok"
        assert client.get("/generate").json() == "ok"
        assert calls == 4


def test_circuit_recovery_ignores_late_success_and_releases_cancelled_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 5.0
    monkeypatch.setattr("zhiju.model_gateway.chat.monotonic", lambda: now)
    circuit = ChatCircuit()
    with circuit.call():
        with pytest.raises(ChatModelError, match="限流"), circuit.call():
            raise ChatModelError("限流", "rate_limited")
    with pytest.raises(ChatModelError, match="15 秒"):
        circuit.check_available()
    now += 15
    with pytest.raises(asyncio.CancelledError), circuit.call():
        with pytest.raises(ChatModelError, match="确认模型"):
            circuit.check_available()
        raise asyncio.CancelledError
    with circuit.call():
        pass
    circuit.check_available()


def test_only_consecutive_service_errors_trip_the_circuit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 1.0
    monkeypatch.setattr("zhiju.model_gateway.chat.monotonic", lambda: now)
    circuit = ChatCircuit()
    for code in ("timeout", "timeout", "invalid_response", "timeout", "unavailable"):
        with pytest.raises(ChatModelError, match="故障"), circuit.call():
            raise ChatModelError("故障", code)
    circuit.check_available()
    for advance in (0, 30):
        now += advance
        with pytest.raises(ChatModelError, match="超时"), circuit.call():
            raise ChatModelError("超时", "timeout")
        with pytest.raises(ChatModelError, match="30 秒"):
            circuit.check_available()


@pytest.mark.parametrize(
    "data",
    [
        frame({"content": "partial"}),
        frame({"reasoning_content": "thought"}, "stop"),
        frame({"content": "partial"}, "length"),
    ],
)
def test_model_rejects_incomplete_or_empty_output(data: str) -> None:
    async def run() -> None:
        transport = httpx.MockTransport(lambda request: httpx.Response(200, text=data))
        async with ChatModelClient(chat_settings(), transport=transport) as client:
            with pytest.raises(ChatModelError):
                _ = [item async for item in client.stream([HumanMessage("public")])]

    asyncio.run(run())


class WaitingStream(httpx.AsyncByteStream):
    def __init__(self) -> None:
        self.closed = False
        self.started = asyncio.Event()

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield frame({"content": "partial"}).encode()
        self.started.set()
        await asyncio.Event().wait()

    async def aclose(self) -> None:
        self.closed = True


def test_circuit_counts_generation_deadlines_only_while_waiting_on_model() -> None:
    async def source(stream: WaitingStream) -> AsyncGenerator[ChatEvent]:
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, stream=stream)
        )
        yield ChatEvent("status", {"stage": "generating"})
        async with (
            ChatModelClient(chat_settings(), transport=transport) as client,
            aclosing(client.stream([HumanMessage("public")])) as chunks,
        ):
            async for chunk in chunks:
                yield ChatEvent("delta", {"text": chunk.text})

    async def run() -> None:
        runtime = ChatRuntime()
        circuit = ChatCircuit()
        with current_chat_circuit.set(circuit):
            for reason in ["cancelled", "deep_timeout"] + ["model_timeout"] * 3:
                circuit.check_available()
                stream = WaitingStream()
                job = runtime.start(uuid4(), source(stream))
                # 确认已经进入上游流，再触发外层时限，避免依赖两个计时器的先后。
                await asyncio.wait_for(stream.started.wait(), timeout=3)
                if reason == "cancelled":
                    job.cancel()
                else:
                    job.expire(reason)
                await job.task
                assert stream.closed
        with pytest.raises(ChatModelError, match="30 秒"):
            circuit.check_available()

    asyncio.run(run())


@pytest.mark.parametrize("cancel", [True, False])
def test_model_cancellation_and_total_timeout_close_transport(cancel: bool) -> None:
    async def run() -> None:
        stream = WaitingStream()
        settings = chat_settings()
        settings.llm_timeout_seconds = 0.05 if not cancel else 5
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, stream=stream)
        )
        async with ChatModelClient(settings, transport=transport) as client:

            async def consume() -> None:
                _ = [item async for item in client.stream([HumanMessage("public")])]

            task = asyncio.create_task(consume())
            await stream.started.wait()
            if cancel:
                task.cancel()
            with pytest.raises(asyncio.CancelledError if cancel else ChatModelError):
                await task
        assert stream.closed

    asyncio.run(run())


@pytest.mark.parametrize(
    "url",
    [
        "http://model.example",
        "https://key@model.example",
        "https://model.example?secret=x",
        "https://model.example/#x",
    ],
)
def test_model_rejects_unsafe_configuration(url: str) -> None:
    settings = chat_settings()
    settings.llm_base_url = url
    with pytest.raises(ChatModelError):
        ChatModelClient(settings)
