"""产品回答的官方Ragas相关性与事实正确性；独立环境、无自动重试。"""

import asyncio
import base64
import hashlib
import json
import math
import os
import struct
from collections import Counter
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import httpx

# 必须在首次导入Ragas之前禁用遥测；不要依赖测试或调用者的导入顺序。
os.environ["RAGAS_DO_NOT_TRACK"] = "true"

from instructor.core.exceptions import InstructorError
from openai import APIError, AsyncOpenAI
from ragas.embeddings.openai_provider import OpenAIEmbeddings
from ragas.llms import llm_factory
from ragas.metrics.collections import AnswerRelevancy, FactualCorrectness

from evaluation.quality_protocol import ResponseAnnotation, case_fingerprint
from evaluation.ragas_evaluation import RagasConfig, save_exclusive

ProductMetric = Literal["answer_relevancy", "factual_correctness"]


@dataclass(frozen=True)
class EmbeddingConfig:
    """相关性评分专用配置；不隐式借用入库Embedding额度。"""

    model: str
    base_url: str
    api_key: str = field(repr=False)


def _digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def _valid_endpoint(base_url: str) -> None:
    url = httpx.URL(base_url)
    if (
        url.scheme != "https"
        or not url.host
        or url.userinfo
        or url.query
        or url.fragment
    ):
        raise ValueError("评分端点必须为不带凭据或查询参数的HTTPS地址")


class ProductTransport(httpx.AsyncBaseTransport):
    """物理请求前持久化计数，逐阶段校验，异常后停止后续外发。"""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        directory: Path,
        config: RagasConfig | EmbeddingConfig,
        metric: ProductMetric,
        *,
        embeddings: bool = False,
    ) -> None:
        self.inner, self.directory, self.config = inner, directory, config
        self.metric, self.embeddings = metric, embeddings
        self.limit = 2 if embeddings else (3 if metric == "answer_relevancy" else 4)
        self.calls = 0
        self.fatal = False
        self.failure: str | None = None
        self.payloads: list[dict[str, Any]] = []
        self.usage: list[object] = []
        self.dimension: int | None = None
        directory.mkdir(parents=True, exist_ok=True)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        suffix = "/embeddings" if self.embeddings else "/chat/completions"
        body = await request.aread()
        if self.fatal or self.calls >= self.limit:
            raise ValueError("评分已停止或超过物理请求上限")
        if (
            request.method != "POST"
            or str(request.url) != self.config.base_url.rstrip("/") + suffix
            or len(body) > 64000
        ):
            raise ValueError("非冻结评分端点或输入过大")
        sent = json.loads(body)
        if sent.get("model") != self.config.model:
            raise ValueError("评分模型与冻结配置不一致")
        self.calls += 1
        name = f"{self.calls:02}"
        save_exclusive(
            self.directory / f"{name}.started.json",
            {
                "model": self.config.model,
                "request_sha256": hashlib.sha256(body).hexdigest(),
                "input_bytes": len(body),
            },
        )
        try:
            response = await self.inner.handle_async_request(request)
            await response.aread()
            try:
                data = response.json()
            except ValueError:
                data = {"invalid_json": True}
            save_exclusive(
                self.directory / f"{name}.response.json",
                {"status": response.status_code, "body": data},
            )
            if response.status_code != 200:
                self.fatal = True
                self.failure = "provider_http"
                return response
        except httpx.HTTPError as exc:
            self.fatal = True
            self.failure = "network"
            save_exclusive(
                self.directory / f"{name}.failure.json",
                {"failure": type(exc).__name__, "category": self.failure},
            )
            raise
        except ValueError, KeyError, IndexError, TypeError:
            self.fatal = True
            raise
        try:
            if not isinstance(data, dict):
                raise ValueError("供应商输出必须是对象")
            self.usage.append(data.get("usage"))
            if self.embeddings:
                self._validate_vectors(data, sent)
            else:
                self._validate_chat(data)
        except (ValueError, KeyError, IndexError, TypeError, OverflowError) as exc:
            self.fatal = True
            self.failure = "response_validation"
            save_exclusive(
                self.directory / f"{name}.failure.json",
                {"failure": type(exc).__name__, "category": self.failure},
            )
            raise
        return response

    def _validate_chat(self, data: dict[str, Any]) -> None:
        choice = data["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("评分输出未完整结束")
        result = json.loads(choice["message"]["content"])
        if not isinstance(result, dict):
            raise ValueError("评分阶段输出无效")
        if self.metric == "answer_relevancy":
            if (
                not isinstance(result.get("question"), str)
                or not result["question"].strip()
                or type(result.get("noncommittal")) is not int
                or result["noncommittal"] not in (0, 1)
            ):
                raise ValueError("反向问题为空或相关性标记无效")
        elif self.calls in (1, 3):
            claims = result.get("claims")
            if (
                not isinstance(claims, list)
                or not claims
                or any(not isinstance(c, str) or not c.strip() for c in claims)
            ):
                raise ValueError("事实拆分为空或无效")
        else:
            verdicts = result["statements"]
            if Counter(self.payloads[-1]["claims"]) != Counter(
                v["statement"] for v in verdicts
            ):
                raise ValueError("事实判定缺项或改变了事实")
            if any(
                type(v["verdict"]) is not int or v["verdict"] not in (0, 1)
                for v in verdicts
            ):
                raise ValueError("事实判定必须为0或1")
        self.payloads.append(result)

    def _validate_vectors(self, data: dict[str, Any], sent: dict[str, Any]) -> None:
        inputs = sent["input"]
        expected = len(inputs) if isinstance(inputs, list) else 1
        if expected != (1 if self.calls == 1 else 3):
            raise ValueError("相关性Embedding输入数量不匹配")
        vectors = data["data"]
        if len(vectors) != expected:
            raise ValueError("Embedding返回数量不匹配")
        for index, item in enumerate(vectors):
            vector = item["embedding"]
            if isinstance(vector, str):
                # SDK 默认请求 Base64 float32。这里只校验，原响应交还 SDK 解码。
                packed = base64.b64decode(vector, validate=True)
                if not packed or len(packed) % 4:
                    raise ValueError("Embedding Base64 字节长度无效")
                vector = list(struct.unpack(f"<{len(packed) // 4}f", packed))
            if (
                type(item["index"]) is not int
                or item["index"] != index
                or not isinstance(vector, list)
                or not vector
            ):
                raise ValueError("Embedding索引或向量无效")
            if any(
                type(x) not in (float, int) or not math.isfinite(x) for x in vector
            ) or not any(vector):
                raise ValueError("Embedding必须有限且非零")
            if self.dimension is not None and self.dimension != len(vector):
                raise ValueError("Embedding维度不一致")
            self.dimension = len(vector)

    async def aclose(self) -> None:
        await self.inner.aclose()


async def _client(
    stack: AsyncExitStack,
    config: RagasConfig | EmbeddingConfig,
    audit: ProductTransport,
) -> AsyncOpenAI:
    http = await stack.enter_async_context(
        httpx.AsyncClient(
            transport=audit, timeout=60, trust_env=False, follow_redirects=False
        )
    )
    # 与既有适配相同，SDK运行时支持legacy httpx；类型仅声明httpx2。
    return await stack.enter_async_context(
        AsyncOpenAI(
            api_key=config.api_key,
            base_url=config.base_url,
            http_client=http,  # type: ignore[arg-type]
            max_retries=0,
        )
    )


async def score_product_metric(
    case: Mapping[str, Any],
    annotation: ResponseAnnotation,
    config: RagasConfig,
    directory: Path,
    *,
    metric: ProductMetric,
    reference: str | None = None,
    embedding: EmbeddingConfig | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    embedding_transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """官方指标逐条评分；调用者负责批次授权，跳过项0请求，结果不能冒充人评。

    F1最多4次Chat；相关性固定strictness=3，最多3次Chat与2次Embedding。
    相关性保留原始余弦分数[-1,1]，不裁剪负数；F1范围[0,1]。
    """
    if (
        metric not in ("answer_relevancy", "factual_correctness")
        or version("ragas") != "0.4.3"
    ):
        raise ValueError("指标或Ragas版本不匹配")
    fingerprint = case_fingerprint(case)
    if annotation.input_sha256 != fingerprint:
        raise ValueError("回答类型复核未绑定当前输入")
    if (
        config.model not in ("qwen3.7-plus", "deepseek-flash")
        or config.max_output_tokens != 4096
    ):
        raise ValueError("非冻结模型或输出限制")
    _valid_endpoint(config.base_url)
    if embedding:
        _valid_endpoint(embedding.base_url)
        if not embedding.model.strip():
            raise ValueError("Embedding模型不能为空")
    directory.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "implementation": "ragas-0.4.3/collections",
        "metric": metric,
        "status": "unknown",
        "score": None,
        "source": "ai_assisted",
        "fatal": False,
        "input_sha256": fingerprint,
        "annotation": annotation.model_dump(),
        "reference_sha256": _digest(reference)
        if metric == "factual_correctness" and reference
        else None,
        "config": {
            "model": config.model,
            "base_url": config.base_url,
            "max_output_tokens": config.max_output_tokens,
            "embedding_model": embedding.model if embedding else None,
            "embedding_base_url": embedding.base_url if embedding else None,
            "strictness": 3 if metric == "answer_relevancy" else None,
            "mode": "f1" if metric == "factual_correctness" else None,
            "atomicity": "high" if metric == "factual_correctness" else None,
            "coverage": "high" if metric == "factual_correctness" else None,
        },
        "requests": {"chat": 0, "embedding": 0},
        "cost": "unknown",
        "failure": None,
    }
    save_exclusive(directory / "metric.started.json", result)
    reason = None
    if annotation.response_kind == "pure_refusal":
        result["status"] = "not_applicable"
        reason = "纯拒答单独评价决策与解释"
    elif annotation.response_kind != "answer":
        reason = "混合或未知回答等待复核"
    elif metric == "factual_correctness" and (
        not isinstance(reference, str) or not reference.strip()
    ):
        reason = "缺少参考答案"
    elif metric == "answer_relevancy" and embedding is None:
        reason = "缺少独立Embedding配置"
    if reason:
        result["reason"] = reason
        save_exclusive(directory / "result.json", result)
        return result
    audit = ProductTransport(
        transport or httpx.AsyncHTTPTransport(retries=0),
        directory / "chat",
        config,
        metric,
    )
    embed_audit: ProductTransport | None = None
    cancelled = False
    try:
        async with AsyncExitStack() as stack:
            client = await _client(stack, config, audit)
            extra = (
                {"enable_thinking": False}
                if config.model == "qwen3.7-plus"
                else {"thinking": {"type": "disabled"}}
            )
            llm = llm_factory(
                config.model,
                client=client,
                adapter="instructor",
                provider="openai",
                max_retries=0,
                temperature=0,
                top_p=1,
                max_tokens=4096,
                extra_body=extra,
            )
            if metric == "factual_correctness":
                if reference is None:
                    raise ValueError("缺少参考答案")
                scorer = FactualCorrectness(
                    llm=llm, mode="f1", atomicity="high", coverage="high"
                )
                score = await scorer.ascore(
                    response=case["target"], reference=reference
                )
            else:
                if embedding is None:
                    raise ValueError("缺少Embedding配置")
                embed_audit = ProductTransport(
                    embedding_transport or httpx.AsyncHTTPTransport(retries=0),
                    directory / "embedding",
                    embedding,
                    metric,
                    embeddings=True,
                )
                embed_client = await _client(stack, embedding, embed_audit)
                relevance = AnswerRelevancy(
                    llm=llm,
                    embeddings=OpenAIEmbeddings(
                        client=embed_client, model=embedding.model
                    ),
                    strictness=3,
                )
                score = await relevance.ascore(
                    user_input=case["question"], response=case["target"]
                )
            value = float(score.value)
            lower = -1 if metric == "answer_relevancy" else 0
            if not math.isfinite(value) or not lower <= value <= 1:
                raise ValueError("官方分数越界或非有限值")
            result.update(status="measured", score=value)
    except asyncio.CancelledError:
        cancelled = True
        result["failure"] = "CancelledError"
    except (
        APIError,
        InstructorError,
        httpx.HTTPError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
    ) as exc:
        # SDK 会把传输钩子抛出的本地校验异常包装成 APIConnectionError。
        category = (embed_audit.failure if embed_audit else None) or audit.failure
        result["failure"] = (
            category if category == "response_validation" else type(exc).__name__
        )
        result["failure_category"] = category
    finally:
        result["requests"] = {
            "chat": audit.calls,
            "embedding": embed_audit.calls if embed_audit else 0,
        }
        result["fatal"] = (
            cancelled or audit.fatal or bool(embed_audit and embed_audit.fatal)
        )
        result["usage"] = {
            "chat": audit.usage,
            "embedding": embed_audit.usage if embed_audit else [],
        }
        save_exclusive(directory / "result.json", result)
    if cancelled:
        raise asyncio.CancelledError
    return result
