"""检索和生成借用应用内各自的直连连接池，鉴权和 Cookie 留在请求客户端。"""

from contextvars import ContextVar

import httpx
from pydantic import SecretStr


class BorrowedTransport(httpx.BaseTransport):
    """只转发请求。沿用 BaseTransport 的空 close，由应用关闭底层连接池。"""

    def __init__(self, transport: httpx.HTTPTransport) -> None:
        self._transport = transport

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._transport.handle_request(request)


class BorrowedAsyncTransport(httpx.AsyncBaseTransport):
    """每次生成独立关闭响应流，异步连接池在应用所处事件循环内统一关闭。"""

    def __init__(self, transport: httpx.AsyncHTTPTransport) -> None:
        self._transport = transport

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return await self._transport.handle_async_request(request)


current_transport: ContextVar[BorrowedTransport | None] = ContextVar(
    "retrieval_transport", default=None
)
current_chat_transport: ContextVar[BorrowedAsyncTransport | None] = ContextVar(
    "chat_transport", default=None
)


def create_client(
    api_key: SecretStr,
    timeout_seconds: float,
    proxy_url: SecretStr | None,
    transport: httpx.BaseTransport | None,
) -> httpx.Client:
    """代理、显式传输和独立 worker 继续使用各自的连接。"""
    if transport is None and not proxy_url:
        transport = current_transport.get()
    return httpx.Client(
        headers={"Authorization": "Bearer " + api_key.get_secret_value()},
        timeout=timeout_seconds,
        trust_env=False,
        follow_redirects=False,
        proxy=proxy_url.get_secret_value() if proxy_url else None,
        transport=transport,
    )
