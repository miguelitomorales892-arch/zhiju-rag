"""评价协议v2的Ragas入口：适用性路由和证据留存，不改官方算法。"""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx

from evaluation.quality_protocol import (
    MetricResult,
    ResponseAnnotation,
    case_fingerprint,
)
from evaluation.ragas_evaluation import RagasConfig, save_exclusive, score_faithfulness


async def score_response_faithfulness(
    case: Mapping[str, Any],
    annotation: ResponseAnnotation,
    config: RagasConfig,
    directory: Path,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """按已记录的回答类型路由，最多两请求；调用者负责整批授权与上限。"""
    # 在创建运行目录前检查标注是否属于当前完整输入，防止串题或修改证据后沿用。
    if annotation.input_sha256 != case_fingerprint(case):
        raise ValueError("标注输入哈希与当前问题、回答或证据不一致")
    directory.mkdir(parents=True, exist_ok=True)
    metadata = {"protocol": "quality-v2", "annotation": annotation.model_dump()}
    save_exclusive(directory / "route.started.json", metadata)
    requests = 0
    fatal = False
    official_trace: str | None = None
    if annotation.response_kind == "pure_refusal":
        metric = MetricResult(
            status="not_applicable",
            reason="纯拒答不使用事实支持度；拒答质量需单独评估",
            source=annotation.source,
        )
    elif annotation.response_kind != "answer":
        metric = MetricResult(
            status="unknown",
            reason="回答类型未知或混合；需要复核，不能自动删去拒答句",
            source=annotation.source,
        )
    elif not case["evidence"]:
        metric = MetricResult(
            status="unknown", reason="有事实回答但上下文为空，无法运行官方证据支持评分"
        )
    else:
        raw = await score_faithfulness(
            case, config, directory / "official", transport=transport
        )
        requests, fatal = raw["requests"], raw["fatal"]
        official_trace = "official/result.json"
        metric = MetricResult(
            status="measured" if raw["score"] is not None else "unknown",
            value=raw["score"],
            reason="官方事实支持比例；不等于正确性或无幻觉金标"
            if raw["score"] is not None
            else f"官方评分未完成：{raw['failure']}",
        )
    result = {
        **metadata,
        "metric": metric.model_dump(),
        "requests": requests,
        "fatal": fatal,
        "official_trace": official_trace,
    }
    save_exclusive(directory / "result.json", result)
    return result
