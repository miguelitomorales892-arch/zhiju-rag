"""分维度评价的记录契约；不推断语义，不把AI诊断转换为人工验收。"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ReviewSource = Literal["human_reviewed", "ai_assisted", "unreviewed"]


def case_fingerprint(case: Mapping[str, Any]) -> str:
    """将标注绑定问题、完整回答及证据；金标等旁路字段不进入哈希。"""
    inputs = {key: case.get(key) for key in ("question", "target", "evidence")}
    for key in ("question", "target"):
        text = inputs[key]
        if not isinstance(text, str) or not text.strip():
            raise ValueError("问题和回答必须为非空文本")
    evidence = inputs["evidence"]
    # 无证据可用于拒答复核；已提供的证据条目本身仍必须有效。
    if not isinstance(evidence, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("text"), str)
        or not item["text"].strip()
        for item in evidence
    ):
        raise ValueError("证据必须是文本条目列表，可以为空")
    return hashlib.sha256(
        json.dumps(inputs, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


class ResponseAnnotation(BaseModel):
    """对冻结输入的显式复核；pure_refusal表示没有事实断言的纯拒答。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    response_kind: Literal["answer", "pure_refusal", "mixed", "unknown"] = "unknown"
    source: ReviewSource = "unreviewed"
    reviewer: str | None = None
    reason: str | None = None
    corpus_answerable: bool | None = None
    context_answerable: bool | None = None

    @model_validator(mode="after")
    def validate_review(self) -> ResponseAnnotation:
        if self.corpus_answerable is False and self.context_answerable is True:
            raise ValueError("同一范围的知识库不可答与实际上下文可答相矛盾")
        if self.source == "unreviewed":
            if (
                self.response_kind != "unknown"
                or self.corpus_answerable is not None
                or self.context_answerable is not None
            ):
                raise ValueError("未复核不能携带已判定的类型或可回答性")
        elif not (
            self.reviewer
            and self.reviewer.strip()
            and self.reason
            and self.reason.strip()
        ):
            raise ValueError("已复核记录必须说明复核者与依据")
        return self


class MetricResult(BaseModel):
    """不适用和未知都没有分数；measured仍不代表达到验收门槛。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    status: Literal["measured", "unknown", "not_applicable"]
    value: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    reason: str = Field(min_length=1)
    source: ReviewSource = "ai_assisted"

    @model_validator(mode="after")
    def validate_status(self) -> MetricResult:
        if not self.reason.strip():
            raise ValueError("需要非空依据")
        if (self.status == "measured") != (self.value is not None):
            raise ValueError("只有已测指标可携带数值，且必须提供数值")
        if self.source == "unreviewed" and self.status != "unknown":
            raise ValueError("未复核记录只能标未知")
        return self


def summarize_metric(rows: Sequence[MetricResult]) -> dict[str, Any]:
    """按单个维度、单一来源汇总；显示未知覆盖率，不自动生成通过结论。"""
    sources = {row.source for row in rows}
    if len(sources) > 1:
        raise ValueError("不同评分来源必须分层报告，不能混算")
    values = [row.value for row in rows if row.value is not None]
    inapplicable = sum(row.status == "not_applicable" for row in rows)
    eligible = len(rows) - inapplicable
    return {
        "total": len(rows),
        "measured": len(values),
        "unknown": sum(row.status == "unknown" for row in rows),
        "not_applicable": inapplicable,
        "eligible": eligible,
        "coverage": len(values) / eligible if eligible else None,
        "measured_mean": sum(values) / len(values) if values else None,
        "source": next(iter(sources)) if sources else None,
        "acceptance": "not_evaluated",
    }


def refusal_metrics(annotation: ResponseAnnotation) -> dict[str, MetricResult]:
    """只比较显式复核标签；决策匹配不验证拒答解释、事实或答案正确性。"""
    source = annotation.source
    unknown = MetricResult(status="unknown", reason="缺少所需复核标签", source=source)
    result = {
        "context_decision_match": unknown,
        "corpus_false_refusal": unknown,
        "retrieval_gap": unknown,
    }
    kind = annotation.response_kind
    refused = kind == "pure_refusal"
    if kind in ("answer", "pure_refusal") and annotation.context_answerable is not None:
        result["context_decision_match"] = MetricResult(
            status="measured",
            value=float(refused != annotation.context_answerable),
            reason="回答/拒答决策与当前证据是否足够匹配；不代表语义正确",
            source=source,
        )
    if annotation.corpus_answerable is False:
        for key in ("corpus_false_refusal", "retrieval_gap"):
            result[key] = MetricResult(
                status="not_applicable",
                reason="库内不可答题不进入此分母",
                source=source,
            )
    elif annotation.corpus_answerable is True:
        if kind in ("answer", "pure_refusal"):
            result["corpus_false_refusal"] = MetricResult(
                status="measured",
                value=float(refused),
                reason="库内可答题是否被纯拒答；越低越好",
                source=source,
            )
        if annotation.context_answerable is not None:
            result["retrieval_gap"] = MetricResult(
                status="measured",
                value=float(not annotation.context_answerable),
                reason="库内有答案但实际上下文不足；越低越好",
                source=source,
            )
    return result
