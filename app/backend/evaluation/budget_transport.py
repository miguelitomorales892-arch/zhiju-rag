"""评分器物理HTTP边界的共享预算；与各Ragas指标内部审计嵌套使用。"""

import asyncio

import httpx

from evaluation.batch_budget import BatchBudget


class BudgetTransport(httpx.AsyncBaseTransport):
    """每请求持久预留；首个HTTP/网络失败或取消停止整个本地评分批次。"""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        budget: BatchBudget,
        kind: str,
        namespace: str,
    ) -> None:
        self.inner, self.budget = inner, budget
        self.kind, self.namespace = kind, namespace
        self.counter = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.counter += 1
        self.budget.reserve(self.kind, f"{self.namespace}:{self.counter}")
        try:
            response = await self.inner.handle_async_request(request)
            # 在传输层完成读取，读取中断也必须触发全批停止。
            await response.aread()
            if response.status_code != 200:
                self.budget.stop("http_failure")
            return response
        except asyncio.CancelledError:
            self.budget.stop("cancelled")
            raise
        except httpx.HTTPError:
            self.budget.stop("network_failure")
            raise

    async def aclose(self) -> None:
        await self.inner.aclose()
