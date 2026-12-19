"""Ragas官方Faithfulness的受控适配；仅供独立evaluation环境使用。"""

import hashlib
import json
import math
import os
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib.metadata import version
from pathlib import Path
from typing import Any

import httpx

# 在导入官方组件之前关闭其使用统计，不将评测活动发送到第三方遥测。
os.environ["RAGAS_DO_NOT_TRACK"] = "true"

from instructor.core.exceptions import InstructorError
from openai import APIError, AsyncOpenAI
from ragas.llms import llm_factory
from ragas.metrics.collections import Faithfulness


@dataclass(frozen=True)
class RagasConfig:
    model: str
    base_url: str
    api_key: str = field(repr=False)
    max_output_tokens: int = 4096


def save_exclusive(path: Path, data: object) -> None:
    """先持久化开始标记；残留标记不允许自动重发付费调用。"""
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())


def build_ragas_inputs(case: Mapping[str, Any]) -> dict[str, Any]:
    """仅传官方三项输入，不传人工标签、旧模型分数或完整回答上下文。"""
    question, response = case.get("question"), case.get("target")
    evidence = case.get("evidence")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("问题不能为空")
    if not isinstance(response, str) or not response.strip():
        raise ValueError("待评回答不能为空")
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("证据不能为空")
    contexts = [item.get("text") for item in evidence if isinstance(item, dict)]
    if len(contexts) != len(evidence) or any(
        not isinstance(c, str) or not c.strip() for c in contexts
    ):
        raise ValueError("证据必须为非空文本")
    return {
        "user_input": question,
        "response": response,
        "retrieved_contexts": contexts,
    }


class AuditTransport(httpx.AsyncBaseTransport):
    """审计真实HTTP边界，每条回答最多两次外发，无重试、无重定向。"""

    def __init__(
        self, inner: httpx.AsyncBaseTransport, directory: Path, config: RagasConfig
    ) -> None:
        self.inner = inner
        self.directory = directory
        self.config = config
        self.calls = 0
        self.fatal = False
        self.responses: list[dict[str, Any]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        expected = self.config.base_url.rstrip("/") + "/chat/completions"
        if str(request.url) != expected or request.method != "POST":
            raise ValueError("拒绝非冻结供应商请求")
        body = await request.aread()
        if len(body) > 64000 or self.calls >= 2:
            raise ValueError("超过单项输入或两次外发上限")
        self.calls += 1
        name = f"{self.calls:02}"
        save_exclusive(
            self.directory / (name + ".started.json"),
            {
                "model": self.config.model,
                "request_sha256": hashlib.sha256(body).hexdigest(),
                "input_bytes": len(body),
            },
        )
        try:
            response = await self.inner.handle_async_request(request)
            await response.aread()
        except httpx.HTTPError as exc:
            self.fatal = True
            save_exclusive(
                self.directory / (name + ".response.json"),
                {"failure": type(exc).__name__},
            )
            raise
        self.fatal = response.status_code != 200
        # 只保留模型返回体和状态；请求Authorization及响应头不落盘。
        try:
            data = response.json()
        except ValueError:
            data = {"invalid_json": True}
        save_exclusive(
            self.directory / (name + ".response.json"),
            {"status": response.status_code, "body": data},
        )
        self.responses.append(
            data if isinstance(data, dict) else {"invalid_schema": True}
        )
        return response

    async def aclose(self) -> None:
        await self.inner.aclose()


def validate_pipeline_responses(
    responses: list[dict[str, Any]],
) -> tuple[list[str], list[dict[str, Any]]]:
    """核对阶段完整性及0/1契约，不重新实现官方语义判定或比例算法。"""
    if len(responses) != 2:
        raise ValueError("评分未完成两个阶段")
    parsed = []
    for response in responses:
        choice = response["choices"][0]
        if choice["finish_reason"] != "stop":
            raise ValueError("输出被截断")
        parsed.append(json.loads(choice["message"]["content"]))
    statements = parsed[0]["statements"]
    verdicts = parsed[1]["statements"]
    if not statements or any(
        not isinstance(s, str) or not s.strip() for s in statements
    ):
        raise ValueError("事实提取为空或无效")
    if Counter(statements) != Counter(v["statement"] for v in verdicts):
        raise ValueError("判定遗漏、增加或改写了待判事实")
    if any(
        type(v["verdict"]) is not int or v["verdict"] not in (0, 1) for v in verdicts
    ):
        raise ValueError("判定必须为0或1")
    return statements, verdicts


async def score_faithfulness(
    case: Mapping[str, Any],
    config: RagasConfig,
    directory: Path,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """运行官方两阶段指标；失败为未知，不当0分，不重试已开始的样本。"""
    if version("ragas") != "0.4.3":
        raise ValueError("Ragas版本不匹配")
    if (
        config.model not in ("qwen3.7-plus", "deepseek-flash")
        or config.max_output_tokens != 4096
    ):
        raise ValueError("不在本批冻结模型及输出限制内")
    inputs = build_ragas_inputs(case)
    directory.mkdir(parents=True, exist_ok=True)
    save_exclusive(
        directory / "case.started.json",
        {
            "model": config.model,
            "input_sha256": hashlib.sha256(
                json.dumps(inputs, sort_keys=True).encode()
            ).hexdigest(),
        },
    )
    audit = AuditTransport(
        transport or httpx.AsyncHTTPTransport(retries=0), directory, config
    )
    result: dict[str, Any] = {
        "implementation": "ragas-0.4.3/collections.Faithfulness",
        "score": None,
        "supported": None,
        "failure": None,
        "fatal": False,
    }
    extra = (
        {"enable_thinking": False}
        if config.model == "qwen3.7-plus"
        else {"thinking": {"type": "disabled"}}
    )
    try:
        async with httpx.AsyncClient(
            transport=audit, timeout=60, trust_env=False, follow_redirects=False
        ) as http_client:
            async with AsyncOpenAI(
                api_key=config.api_key,
                base_url=config.base_url,
                # SDK 3.3.0明确兼容legacy httpx，类型声明仅列httpx2；真实离线链路已覆盖。
                http_client=http_client,  # type: ignore[arg-type]
                max_retries=0,
            ) as client:
                llm = llm_factory(
                    config.model,
                    client=client,
                    adapter="instructor",
                    provider="openai",
                    max_retries=0,
                    temperature=0,
                    top_p=1,
                    max_tokens=config.max_output_tokens,
                    extra_body=extra,
                )
                metric = Faithfulness(llm=llm)
                score = await metric.ascore(**inputs)
                statements, verdicts = validate_pipeline_responses(audit.responses)
                value = float(score.value)
                if not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError("评分不是有效比例")
                result.update(
                    score=value,
                    supported=value == 1.0,
                    statements=statements,
                    verdicts=verdicts,
                )
    except (
        APIError,
        InstructorError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
    ) as exc:
        result["failure"] = type(exc).__name__
    result.update(
        fatal=audit.fatal,
        requests=audit.calls,
        usage=[response.get("usage") for response in audit.responses],
    )
    save_exclusive(directory / "result.json", result)
    return result
