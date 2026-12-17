"""服务端生成请求ID，HTTP日志不包含URL参数、身份令牌或正文。"""

import logging
import time
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("zhiju.chat")


class RequestTrace:
    """原生ASGI中间件保留流式取消语义，客户端不能伪造关联ID。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.monotonic()
        status = 500

        async def traced_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                if status >= 400:
                    headers["X-Error-Code"] = {
                        401: "unauthenticated",
                        403: "forbidden",
                        404: "not_found",
                        409: "conflict",
                        422: "invalid_input",
                        429: "rate_limited",
                        503: "service_unavailable",
                    }.get(status, "request_failed")
            await send(message)

        try:
            await self.app(scope, receive, traced_send)
        finally:
            route = scope.get("route")
            logger.info(
                "http request_id=%s method=%s route=%s status=%s total_ms=%s",
                request_id,
                scope["method"],
                getattr(route, "path", "unmatched"),
                status,
                round((time.monotonic() - started) * 1000),
            )
