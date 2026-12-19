"""OpenAI 兼容的同步嵌入接口；错误不包含密钥、原文或响应体。"""

import math
from collections.abc import Sequence
from types import TracebackType
from typing import Self

import httpx

from zhiju.model_gateway.errors import response_code, safe_message
from zhiju.model_gateway.retrieval_http import create_client
from zhiju.settings import Settings

# 不添加角色前缀或归一化。改变输入策略时必须升级版本并重建索引。
EMBEDDING_PREPROCESSING_VERSION = "raw-text-v1"
MAX_INPUT_CHARACTERS = 4096
BATCH_SIZE = 10


class EmbeddingError(Exception):
    """配置、输入或上游嵌入调用失败，可安全展示给调用方。"""

    def __init__(self, message: str, code: str = "invalid_response") -> None:
        super().__init__(message)
        self.code = code


class EmbeddingClient:
    """使用 with 或 close 释放客户端；默认直连且不读取系统代理。

    输入上限按 Python 字符计算，不声称是 token 数；不截断内容。
    当前限制保守低于 qwen3.7-text-embedding-flash 的每项 128000 tokens、
    每批 20 项限制。其他模型的容量需在切换时另行核验。
    """

    def __init__(
        self, settings: Settings, *, transport: httpx.BaseTransport | None = None
    ) -> None:
        try:
            url = httpx.URL(settings.embedding_base_url)
        except httpx.InvalidURL:
            raise EmbeddingError("嵌入服务地址无效") from None
        if (
            url.scheme != "https"
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
            or "?" in settings.embedding_base_url
            or "#" in settings.embedding_base_url
            or settings.embedding_dimensions is None
            or not settings.embedding_model.strip()
            or not settings.embedding_api_key.get_secret_value().strip()
        ):
            raise EmbeddingError("嵌入服务配置不完整或地址不安全")
        self.model = settings.embedding_model
        self.dimensions = settings.embedding_dimensions
        self._url = str(url).rstrip("/") + "/embeddings"
        try:
            self._client = create_client(
                settings.embedding_api_key,
                settings.embedding_timeout_seconds,
                settings.embedding_proxy_url,
                transport,
            )
        except httpx.InvalidURL, ValueError:
            raise EmbeddingError("嵌入服务连接配置无效") from None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """释放本适配器拥有的连接，允许重复关闭。"""
        self._client.close()

    def embed_query(self, text: str) -> list[float]:
        """查询与文档采用相同的原文输入策略。"""
        return self.embed_documents([text])[0]

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """按输入顺序返回向量；任一批失败则整体抛错，不返回部分结果。"""
        if isinstance(texts, str) or any(
            not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_INPUT_CHARACTERS
            for text in texts
        ):
            raise EmbeddingError("嵌入文本必须非空且不超过 4096 字符")
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = list(texts[start : start + BATCH_SIZE])
            try:
                response = self._client.post(
                    self._url,
                    json={
                        "model": self.model,
                        "input": batch,
                        "dimensions": self.dimensions,
                        "encoding_format": "float",
                    },
                )
                response.raise_for_status()
                payload: object = response.json()
            except httpx.TimeoutException:
                raise EmbeddingError(safe_message("timeout"), "timeout") from None
            except httpx.HTTPStatusError as error:
                code = response_code(error.response.status_code)
                raise EmbeddingError(safe_message(code), code) from None
            except httpx.HTTPError, ValueError, RuntimeError:
                # HTTP 异常的原始原因可能带 URL 或正文，禁止沿异常链输出。
                raise EmbeddingError("嵌入服务请求失败") from None
            vectors.extend(_validate_vectors(payload, len(batch), self.dimensions))
        return vectors


def _validate_vectors(
    payload: object, count: int, dimensions: int
) -> list[list[float]]:
    """校验外部动态 JSON，拒绝缺项、重复索引和无法用于余弦检索的向量。"""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise EmbeddingError("嵌入响应格式无效")
    rows = payload["data"]
    if len(rows) != count:
        raise EmbeddingError("嵌入响应数量不符")
    ordered: dict[int, list[float]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise EmbeddingError("嵌入响应格式无效")
        index, vector = row.get("index"), row.get("embedding")
        if (
            type(index) is not int
            or not 0 <= index < count
            or index in ordered
            or not isinstance(vector, list)
            or len(vector) != dimensions
            or any(type(value) not in (int, float) for value in vector)
        ):
            raise EmbeddingError("嵌入响应索引或维度无效")
        try:
            values = [float(value) for value in vector]
        except OverflowError:
            raise EmbeddingError("嵌入响应数值无效") from None
        if not all(math.isfinite(value) for value in values) or not any(values):
            raise EmbeddingError("嵌入响应数值无效")
        ordered[index] = values
    return [ordered[index] for index in range(count)]
