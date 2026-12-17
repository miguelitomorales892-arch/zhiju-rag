import asyncio
import json
from collections.abc import AsyncIterator
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from pydantic import SecretStr

from zhiju.api.dependencies import RuntimeSettings
from zhiju.main import create_app
from zhiju.model_gateway.chat import ChatModelClient, ChatModelError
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


@pytest.mark.parametrize("status", [401, 429, 500, 302])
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

    asyncio.run(run())
    assert calls == 1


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
