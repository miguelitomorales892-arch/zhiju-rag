"""单进程生成配额与有界事件队列，任务完成后才释放实际资源名额。"""

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import aclosing
from uuid import UUID

from zhiju.chat.context import ContextBudgetError
from zhiju.chat.service import AnswerProtocolError
from zhiju.chat.types import ChatEvent, Termination, current_termination
from zhiju.core.errors import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    RateLimitError,
    UnauthenticatedError,
)
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded
from zhiju.model_gateway.chat import ChatModelError
from zhiju.model_gateway.embeddings import EmbeddingError

logger = logging.getLogger("zhiju.chat")


class ChatJob:
    """连接断开只发出一次取消；收尾任务继续占用配额。"""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[ChatEvent | None] = asyncio.Queue(maxsize=16)
        self.task: asyncio.Task[None]
        self.termination = Termination()
        self.cancelled = False
        self.started = False
        self.delivered_text = False
        self.model_timeout_seconds: float = 60
        self.deadline_timer: asyncio.TimerHandle | None = None

    def cancel(self) -> None:
        if not self.cancelled and not self.task.done():
            self.termination.reason = self.termination.reason or "cancelled"
            self.cancelled = True
            if self.started:
                # 生成总时限可能先于模型 SDK 到期，保留原因让正在等待上游的调用识别。
                self.task.cancel(self.termination.reason)

    def expire(self, reason: str = "deep_timeout") -> None:
        """立即通知连接；同步外部调用仍由生产任务收尾并占用名额。"""
        if self.cancelled or self.task.done():
            return
        # 会话/来源监视器可能已因撤权取消生产任务，且正在等待外部线程收尾。
        invalidated = self.task.cancelling() > 0
        self.termination.reason = "source_unavailable" if invalidated else reason
        self.cancel()
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(
            ChatEvent(
                "error",
                {
                    "code": "source_unavailable"
                    if invalidated
                    else (
                        "deep_timeout" if reason == "deep_timeout" else "model_timeout"
                    ),
                    "message": "来源已不可用，请重新提问"
                    if invalidated
                    else (
                        "深入检索已到总时限；请核对已取得的来源，剩余问题可拆开提问。"
                        if reason == "deep_timeout"
                        else "生成或传输超时，回答未完成"
                    ),
                    "partial": self.delivered_text,
                    "clear_evidence": invalidated,
                },
            )
        )
        self.queue.put_nowait(None)

    async def events(self) -> AsyncGenerator[ChatEvent]:
        try:
            while (event := await self.queue.get()) is not None:
                self.delivered_text |= event.event == "delta"
                yield event
        finally:
            self.cancel()


class ChatRuntime:
    """单进程总名额可配置、每账号1项；关闭时等待已启动工作退出。"""

    def __init__(
        self, model_timeout_seconds: float = 60, *, max_concurrent: int = 4
    ) -> None:
        if not 1 <= max_concurrent <= 32:
            raise ValueError("并发名额必须在1到32之间")
        self._jobs: dict[UUID, ChatJob] = {}
        self._model_timeout_seconds = model_timeout_seconds
        self._max_concurrent = max_concurrent

    @property
    def active_count(self) -> int:
        return len(self._jobs)

    def start(
        self,
        actor: UUID,
        source: AsyncIterator[ChatEvent],
        *,
        total_timeout_seconds: float | None = None,
        model_timeout_seconds: float | None = None,
    ) -> ChatJob:
        if actor in self._jobs:
            raise RateLimitError("当前账号还有问答在进行或收尾，请稍后重试")
        if len(self._jobs) >= self._max_concurrent:
            raise RateLimitError("问答服务繁忙，请稍后重试")
        if not isinstance(source, AsyncGenerator):
            raise TypeError("问答事件源必须可关闭")
        job = ChatJob()
        job.model_timeout_seconds = (
            model_timeout_seconds
            if model_timeout_seconds is not None
            else self._model_timeout_seconds
        )
        self._jobs[actor] = job
        job.task = asyncio.create_task(self._produce(actor, job, source))
        if total_timeout_seconds is not None:
            job.deadline_timer = asyncio.get_running_loop().call_later(
                total_timeout_seconds, job.expire
            )
        return job

    async def _produce(
        self,
        actor: UUID,
        job: ChatJob,
        source: AsyncGenerator[ChatEvent],
    ) -> None:
        partial = False
        terminal_sent = False
        job.started = True
        context_token = current_termination.set(job.termination)
        try:
            # 截止时间由消费生成器的任务拥有；慢客户端阻塞队列时，
            # 仍能关闭上游并转换成错误事件，而不是误当作用户取消。
            async with aclosing(source):
                if job.cancelled:
                    raise asyncio.CancelledError
                async for event in source:
                    if (
                        job.deadline_timer is None
                        and event.event == "status"
                        and event.data.get("stage") == "generating"
                    ):
                        # 同一个到期入口先记录原因再取消，避免把服务端超时当作断连。
                        job.deadline_timer = asyncio.get_running_loop().call_later(
                            job.model_timeout_seconds, job.expire, "model_timeout"
                        )
                    partial = partial or event.event == "delta"
                    await job.queue.put(event)
                    if event.event in ("done", "error"):
                        terminal_sent = True
                        if job.deadline_timer is not None:
                            job.deadline_timer.cancel()
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            code = "generation_failed"
            message = "回答未完成，请稍后重试"
            clear = False
            if isinstance(exc, UnauthenticatedError):
                code, message, clear = "session_expired", "登录已失效，请重新登录", True
            elif isinstance(exc, (NotFoundError, ForbiddenError, ConflictError)):
                code, message, clear = (
                    "source_unavailable",
                    "来源已更新或不可用，请重新提问",
                    True,
                )
            elif isinstance(exc, ContextBudgetError):
                code, message = "context_budget_exceeded", str(exc)
            elif isinstance(exc, DeepBudgetExceeded):
                code, message = "model_budget_exceeded", exc.user_message
            elif isinstance(exc, AnswerProtocolError):
                code, message = "model_response_invalid", "模型回答格式无效，回答未完成"
            elif isinstance(exc, ChatModelError):
                message = str(exc)
                if exc.code in {
                    "payment_required",
                    "rate_limited",
                    "circuit_open",
                    "target_extraction_failed",
                    "target_plan_invalid",
                    "target_mismatch",
                }:
                    code = exc.code
                else:
                    code = (
                        "model_timeout"
                        if exc.code == "timeout"
                        else "model_unavailable"
                    )
            elif isinstance(exc, EmbeddingError):
                code, message = (
                    "retrieval_timeout"
                    if exc.code == "timeout"
                    else "retrieval_unavailable",
                    str(exc),
                )
            elif isinstance(exc, TimeoutError):
                code, message = "model_timeout", "生成或传输超时，回答未完成"
            # 不输出异常对象/traceback，其中可能包含上游响应或请求正文。
            logger.warning(
                "chat_failed code=%s error_type=%s", code, type(exc).__name__
            )
            if clear and job.deadline_timer is not None:
                job.deadline_timer.cancel()
            if not job.cancelled and not terminal_sent:
                await job.queue.put(
                    ChatEvent(
                        "error",
                        {
                            "code": code,
                            "message": message,
                            "partial": partial,
                            "clear_evidence": clear,
                        },
                    )
                )
        finally:
            if job.deadline_timer is not None:
                job.deadline_timer.cancel()
            current_termination.reset(context_token)
            self._jobs.pop(actor, None)
            if not job.cancelled:
                await job.queue.put(None)

    async def close(self) -> None:
        jobs = list(self._jobs.values())
        for job in jobs:
            job.cancel()
        await asyncio.gather(*(job.task for job in jobs), return_exceptions=True)
