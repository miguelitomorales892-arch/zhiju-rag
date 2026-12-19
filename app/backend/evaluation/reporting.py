"""可公开复用的指标汇总：固定分母、明确来源，不自动宣告验收通过。"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evaluation.quality_protocol import case_fingerprint

Source = Literal["deterministic", "ai_assisted", "human_reviewed"]

# 数值范围和计算来源是指标契约；所有质量门槛需另由冻结验收协议声明。
METRICS: dict[str, tuple[float, float, Source]] = {
    "ndcg": (0, 1, "deterministic"),
    "mrr": (0, 1, "deterministic"),
    "document_recall": (0, 1, "deterministic"),
    "evidence_recall": (0, 1, "deterministic"),
    "faithfulness": (0, 1, "ai_assisted"),
    "answer_relevancy": (-1, 1, "ai_assisted"),
    "factual_correctness": (0, 1, "ai_assisted"),
    "answer_correctness": (0, 1, "human_reviewed"),
    "answer_completeness": (0, 1, "human_reviewed"),
    "refusal_correctness": (0, 1, "human_reviewed"),
}


class Measurement(BaseModel):
    """单个固定样本的指标值；缺失样本由汇总器补unknown。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    sample_id: str = Field(min_length=1)
    status: Literal["measured", "unknown", "not_applicable"]
    value: float | None = Field(default=None, allow_inf_nan=False)
    reason: str | None = None

    @model_validator(mode="after")
    def check_state(self) -> Self:
        if not self.sample_id.strip():
            raise ValueError("样本ID不能为空白")
        if (self.status == "measured") != (self.value is not None):
            raise ValueError("只有measured必须且允许携带数值")
        if self.status == "not_applicable" and not (
            self.reason and self.reason.strip()
        ):
            raise ValueError("不适用必须记录依据")
        return self


def summarize_series(
    metric: str,
    expected_ids: Sequence[str],
    observations: Sequence[Measurement],
    *,
    source: Source,
) -> dict[str, Any]:
    """对一个数据层/配置/指标/来源做宏平均，缺失保留分母，不混算不同实验。

    调用方按来源层和配置分别调用。expected_ids来自冻结清单，不能从成功结果推导。
    对引用事实计数使用acceptance.semantic_summary的微平均，不传入本函数。
    """
    if metric not in METRICS or source != METRICS[metric][2]:
        raise ValueError("指标与计算来源不一致")
    expected = set(expected_ids)
    if len(expected) != len(expected_ids) or any(not i.strip() for i in expected_ids):
        raise ValueError("冻结样本ID必须唯一且非空")
    indexed: dict[str, Measurement] = {}
    low, high, _ = METRICS[metric]
    for supplied in observations:
        # 即使调用者用model_copy绕过校验，这里仍复核外部边界。
        row = Measurement.model_validate(supplied.model_dump())
        if row.sample_id not in expected or row.sample_id in indexed:
            raise ValueError("结果样本不在冻结范围或重复")
        if row.value is not None and not low <= row.value <= high:
            raise ValueError("分数超出指标范围")
        indexed[row.sample_id] = row
    values = [r.value for r in indexed.values() if r.value is not None]
    excluded = sum(r.status == "not_applicable" for r in indexed.values())
    eligible = len(expected) - excluded
    return {
        "metric": metric,
        "source": source,
        "total": len(expected),
        "measured": len(values),
        "unknown": eligible - len(values),
        "not_applicable": excluded,
        "eligible": eligible,
        "coverage": len(values) / eligible if eligible else None,
        "mean": sum(values) / len(values) if values else None,
        "acceptance": "not_evaluated",
    }


def validate_review_binding(
    inputs: Mapping[str, Any], reference: str, *, expected: str | None = None
) -> str:
    """人工正确性复核同时绑定问题/完整回答/证据和参考答案，防止沿用旧标签。"""
    if not reference.strip():
        raise ValueError("参考答案不能为空")
    payload = {"input_sha256": case_fingerprint(inputs), "reference": reference}
    digest = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    if expected is not None and expected != digest:
        raise ValueError("复核记录不属于当前输入及参考答案")
    return digest
