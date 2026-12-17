"""DeepSeek 的 LangChain 适配：只返回答案正文，管理请求超时与响应流。"""

import asyncio
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import aclosing, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from math import ceil
from time import monotonic
from types import TracebackType
from typing import Self

import httpx
from langchain_core.messages import BaseMessage
from langchain_deepseek import ChatDeepSeek
from langsmith import tracing_context
from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError

from zhiju.model_gateway.errors import response_code, safe_message
from zhiju.model_gateway.retrieval_http import current_chat_transport, current_transport
from zhiju.settings import Settings


class ChatModelError(Exception):
    """可展示的模型错误，不包含供应商响应、凭据或输入正文。"""

    def __init__(self, message: str, code: str = "invalid_response") -> None:
        super().__init__(message)
        self.code = code


class ChatCircuit:
    """同一事件循环内共享。冷却后仅放行一次实际生成，不主动发探测请求。"""

    def __init__(self) -> None:
        self._failures = 0
        self._until = 0.0
        self._probing = False
        self._reason = ""
        self._epoch = 0

    def check_available(self) -> None:
        """检索前可提前拒绝，真正调用模型时仍需重新检查。"""
        if self._probing:
            raise ChatModelError("正在确认模型服务是否恢复，请稍后重试", "circuit_open")
        remaining = ceil(self._until - monotonic())
        if remaining > 0:
            raise ChatModelError(
                f"{safe_message(self._reason)}。问答已暂停，{remaining} 秒后可再试",
                "circuit_open",
            )

    @contextmanager
    def call(self) -> Iterator[None]:
        self.check_available()
        probing = self._until > 0
        self._probing = probing
        epoch = self._epoch
        try:
            yield
        except asyncio.CancelledError as exc:
            # 等待上游期间触发的生成时限也算超时。下游堵塞时流被 aclose，
            # 此处收到的是 GeneratorExit，用户停止和深入检索总时限也不计入。
            if epoch == self._epoch and exc.args == ("model_timeout",):
                self._record_failure("timeout")
            raise
        except ChatModelError as exc:
            # 并发开启熔断前已发出的请求，迟到时不再改变本轮恢复状态。
            if epoch == self._epoch:
                self._record_failure(exc.code)
            raise
        else:
            if epoch == self._epoch:
                self._failures = 0
                self._until = 0
        finally:
            if probing:
                self._probing = False

    def _record_failure(self, code: str) -> None:
        if code == "payment_required":
            seconds = 60
        elif code == "rate_limited":
            seconds = 15
        elif code in ("timeout", "unavailable"):
            self._failures += 1
            if self._failures < 3 and not self._probing:
                return
            seconds = 30
        else:
            # 截断、空回答或请求参数问题不代表整个服务不可用。
            self._failures = 0
            return
        self._reason = code
        self._until = monotonic() + seconds
        self._epoch += 1


current_chat_circuit: ContextVar[ChatCircuit | None] = ContextVar(
    "chat_circuit", default=None
)


@dataclass(frozen=True)
class ChatModelDelta:
    text: str
    usage: dict[str, int] | None = None


class ChatModelClient:
    """每请求独占客户端；不重试生成，不跟随重定向，不读取系统代理。"""

    def __init__(
        self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        try:
            url = httpx.URL(settings.llm_base_url)
        except httpx.InvalidURL:
            raise ChatModelError("回答模型地址无效") from None
        if (
            url.scheme != "https"
            or not url.host
            or url.userinfo
            or "?" in settings.llm_base_url
            or "#" in settings.llm_base_url
            or not settings.llm_model.strip()
            or not settings.llm_api_key.get_secret_value().strip()
        ):
            raise ChatModelError("回答模型配置不完整或地址不安全")
        self._timeout = settings.llm_timeout_seconds
        proxy = (
            settings.llm_proxy_url.get_secret_value()
            if settings.llm_proxy_url
            else None
        )
        direct = transport is None and not proxy
        try:
            self._http = httpx.AsyncClient(
                trust_env=False,
                follow_redirects=False,
                proxy=proxy,
                transport=current_chat_transport.get() if direct else transport,
                timeout=httpx.Timeout(min(self._timeout, 30), connect=10),
            )
            # LangChain 同时构造同步 SDK；即使不调用，也显式隔离代理并负责关闭。
            self._sync_http = httpx.Client(
                trust_env=False,
                follow_redirects=False,
                proxy=proxy,
                transport=current_transport.get() if direct else None,
            )
            effort = settings.llm_reasoning_effort
            self._model = ChatDeepSeek(
                model_name=settings.llm_model,
                api_key=settings.llm_api_key,
                base_url=str(url).rstrip("/"),
                max_retries=0,
                max_tokens=settings.llm_max_output_tokens,
                stream_usage=True,
                timeout=self._timeout,
                http_async_client=self._http,
                http_client=self._sync_http,
                use_responses_api=False,
                reasoning_effort=None if effort == "off" else effort,
                extra_body={
                    "thinking": {"type": "disabled" if effort == "off" else "enabled"}
                },
            )
        except ValueError, httpx.InvalidURL:
            raise ChatModelError("回答模型连接配置无效") from None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()
        self._sync_http.close()

    async def stream(
        self, messages: Sequence[BaseMessage]
    ) -> AsyncGenerator[ChatModelDelta]:
        """在实际模型调用处观察结果，调用方取消或提前关闭时归还探测名额。"""
        circuit = current_chat_circuit.get()
        with circuit.call() if circuit else nullcontext():
            async with aclosing(self._stream(messages)) as stream:
                async for delta in stream:
                    yield delta

    async def _stream(
        self, messages: Sequence[BaseMessage]
    ) -> AsyncGenerator[ChatModelDelta]:
        """流结束必须同时有正文及 stop 标记；中断、截断与空响应不能冒充成功。"""
        has_text = False
        stopped = False
        characters = 0
        try:
            # 即使机器环境开启 LangSmith，也不默认外发本应用的问题和证据。
            with tracing_context(enabled=False):
                async with asyncio.timeout(self._timeout):
                    iterator = self._model.astream(list(messages))
                    if not isinstance(iterator, AsyncGenerator):
                        raise ChatModelError("模型流不支持资源关闭")
                    async with aclosing(iterator) as stream:
                        async for chunk in stream:
                            text = chunk.text
                            characters += len(text)
                            if characters > 65536:
                                raise ChatModelError("回答超过允许长度")
                            has_text = has_text or bool(text.strip())
                            reason = chunk.response_metadata.get("finish_reason")
                            if reason is not None:
                                if reason != "stop":
                                    raise ChatModelError("回答未完整生成")
                                stopped = True
                            usage = None
                            if chunk.usage_metadata is not None:
                                usage = {
                                    name: chunk.usage_metadata[name]
                                    for name in (
                                        "input_tokens",
                                        "output_tokens",
                                        "total_tokens",
                                    )
                                }
                            if text or usage:
                                yield ChatModelDelta(text=text, usage=usage)
            if not stopped or not has_text:
                raise ChatModelError("回答为空或连接意外中断")
        except APITimeoutError, httpx.TimeoutException, TimeoutError:
            raise ChatModelError(safe_message("timeout"), "timeout") from None
        except APIStatusError as error:
            code = response_code(error.status_code)
            if error.status_code < 500 and code == "unavailable":
                code = "invalid_response"
            raise ChatModelError(safe_message(code), code) from None
        except APIConnectionError, httpx.NetworkError:
            raise ChatModelError(safe_message("unavailable"), "unavailable") from None
        except APIError, httpx.HTTPError, ValueError, TypeError, KeyError:
            raise ChatModelError("回答模型暂不可用或响应无效") from None
