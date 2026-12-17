"""真实 HTTP 断连，避免仅用缓冲 TestClient 假定取消已生效。"""

import asyncio
import socket
import threading
import time
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import httpx
import pytest
import uvicorn
from pydantic import SecretStr
from sqlalchemy import Engine

from zhiju.api.dependencies import get_current_user, get_runtime_settings
from zhiju.api.routes import chat
from zhiju.chat.types import ChatEvent, ChatRequest
from zhiju.db.models import User
from zhiju.main import create_app
from zhiju.settings import Settings


@pytest.mark.parametrize("deep_search", [False, True])
def test_real_http_disconnect_closes_generation(
    monkeypatch: pytest.MonkeyPatch,
    deep_search: bool,
) -> None:
    stopped = threading.Event()

    async def source(
        engine: Engine,
        settings: Settings,
        actor_id: UUID,
        token: SecretStr,
        request: ChatRequest,
    ) -> AsyncIterator[ChatEvent]:
        try:
            assert request.deep_search is deep_search
            yield ChatEvent("start", {"request_id": "test"})
            yield ChatEvent("delta", {"text": "公开部分回答"})
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setattr(chat, "stream_task", source)
    app = create_app(Settings(_env_file=None))
    app.dependency_overrides[get_runtime_settings] = lambda: Settings(_env_file=None)
    monkeypatch.setattr("zhiju.chat.observation.persist_trace", lambda *args: None)
    app.dependency_overrides[get_current_user] = lambda: User(
        id=uuid4(), username="test", is_active=True, is_admin=False
    )
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        with httpx.Client(trust_env=False, timeout=5) as client:
            with client.stream(
                "POST",
                f"http://127.0.0.1:{port}/chat/stream",
                headers={"Authorization": "Bearer test-token"},
                json={
                    "question": "公开问题",
                    "knowledge_base_ids": [str(uuid4())],
                    "deep_search": deep_search,
                },
            ) as response:
                assert response.status_code == 200
                for line in response.iter_lines():
                    if "公开部分回答" in line:
                        break
        assert stopped.wait(3), "断连必须关闭问答生成器"
        deadline = time.monotonic() + 3
        while app.state.chat_runtime.active_count and time.monotonic() < deadline:
            time.sleep(0.01)
        assert app.state.chat_runtime.active_count == 0
    finally:
        server.should_exit = True
        thread.join(5)
        sock.close()
    assert not thread.is_alive()
