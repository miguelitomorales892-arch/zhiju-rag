"""千问DashScope文本重排；仅接受完整索引排列，不信任返回的正文。"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import Self

import httpx

from zhiju.model_gateway.errors import response_code, safe_message
from zhiju.model_gateway.retrieval_http import create_client
from zhiju.settings import Settings


class RerankError(Exception):
    """安全错误码供业务层记录降级，不包含地址、凭据或供应商响应。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class RerankResult:
    ranking: list[tuple[int, float]]
    usage: dict[str, int] | None = None


class RerankClient:
    def __init__(
        self, settings: Settings, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        try:
            url = httpx.URL(settings.rerank_base_url)
        except httpx.InvalidURL:
            raise RerankError("not_configured", "重排地址无效") from None
        if (
            url.scheme != "https"
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
            or "?" in settings.rerank_base_url
            or "#" in settings.rerank_base_url
            or not settings.rerank_api_key.get_secret_value().strip()
            or not settings.rerank_model.strip()
        ):
            raise RerankError("not_configured", "重排配置不完整或地址不安全")
        self.model = settings.rerank_model
        self._url = str(url).rstrip("/") + "/services/rerank/text-rerank/text-rerank"
        try:
            self._client = create_client(
                settings.rerank_api_key,
                settings.rerank_timeout_seconds,
                settings.rerank_proxy_url,
                transport,
            )
        except httpx.InvalidURL, ValueError:
            raise RerankError("not_configured", "重排连接配置无效") from None

    @property
    def closed(self) -> bool:
        return self._client.is_closed

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._client.close()

    def rerank(self, query: str, documents: Sequence[str]) -> RerankResult:
        """最多50候选；按字节保守限制输入，不静默截断或丢弃文档。"""
        if not documents:
            return RerankResult([])
        inputs = [query, *documents]
        if (
            isinstance(documents, str)
            or len(documents) > 50
            or any(
                not item.strip() or len(item.encode("utf-8")) > 4000 for item in inputs
            )
            or len(query.encode("utf-8")) * len(documents)
            + sum(len(item.encode("utf-8")) for item in documents)
            > 120000
        ):
            raise RerankError("input_limit", "重排输入超过本地保守限制")
        try:
            response = self._client.post(
                self._url,
                json={
                    "model": self.model,
                    "input": {"query": query, "documents": list(documents)},
                    "parameters": {"top_n": len(documents)},
                },
            )
            response.raise_for_status()
            payload: object = response.json()
        except httpx.TimeoutException:
            raise RerankError("timeout", "重排请求超时") from None
        except httpx.HTTPStatusError as error:
            code = response_code(error.response.status_code)
            raise RerankError(code, safe_message(code)) from None
        except httpx.HTTPError, ValueError, RuntimeError:
            raise RerankError("unavailable", "重排服务暂不可用") from None
        return _validate_response(payload, len(documents))


def _validate_response(payload: object, count: int) -> RerankResult:
    if not isinstance(payload, dict) or not isinstance(payload.get("output"), dict):
        raise RerankError("invalid_response", "重排响应格式无效")
    rows = payload["output"].get("results")
    if not isinstance(rows, list) or len(rows) != count:
        raise RerankError("invalid_response", "重排响应数量无效")
    scores: dict[int, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise RerankError("invalid_response", "重排结果无效")
        index, score = row.get("index"), row.get("relevance_score")
        if (
            type(index) is not int
            or not 0 <= index < count
            or index in scores
            or not isinstance(score, int | float)
            or isinstance(score, bool)
        ):
            raise RerankError("invalid_response", "重排索引或分数无效")
        try:
            number = float(score)
        except OverflowError:
            raise RerankError("invalid_response", "重排分数无效") from None
        if not math.isfinite(number):
            raise RerankError("invalid_response", "重排分数无效")
        scores[index] = number
    usage = payload.get("usage")
    safe_usage = (
        {
            key: value
            for key, value in usage.items()
            if key in ("prompt_tokens", "total_tokens")
            and type(value) is int
            and value >= 0
        }
        if isinstance(usage, dict)
        else None
    )
    return RerankResult(
        sorted(scores.items(), key=lambda item: (-item[1], item[0])), safe_usage
    )
