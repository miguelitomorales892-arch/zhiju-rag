"""可复现验收指标：不把检索命中、ID合法或AI评分当成人工语义结论。"""

import math
import statistics
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def evidence_score(
    groups: Sequence[Sequence[str]], retrieved: Sequence[str]
) -> tuple[float | None, bool | None]:
    """每个组至少命中一个可替代来源；无答案题不进入Recall分母。"""
    if not groups:
        return None, None
    if any(not group for group in groups):
        raise ValueError("证据组不能为空")
    top_five = set(retrieved[:5])
    hits = sum(bool(top_five.intersection(group)) for group in groups)
    return hits / len(groups), hits == len(groups)


def latency_summary(
    elapsed_ms: Sequence[float], *, failures: int, timeouts: int
) -> dict[str, int | float | None]:
    """Nearest-rank P95；必须传入失败和超时的实际耗时。"""
    count = len(elapsed_ms)
    if not 0 <= timeouts <= failures <= count:
        raise ValueError("失败、超时计数与样本数不一致")
    if any(not math.isfinite(value) or value < 0 for value in elapsed_ms):
        raise ValueError("耗时必须为有限非负数")
    values = sorted(elapsed_ms)
    return {
        "samples": count,
        "failures": failures,
        "timeouts": timeouts,
        "failure_rate": failures / count if count else None,
        "p50_ms": statistics.median(values) if count else None,
        "p95_ms": values[math.ceil(count * 0.95) - 1] if count else None,
        "max_ms": max(values) if count else None,
    }


class TurnReview(BaseModel):
    """claim计数由复核者逐条核定；零分母表示不适用。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    correct: bool
    refused: bool
    cited_claims: int = Field(ge=0)
    supported_claims: int = Field(ge=0)
    evidence_claims: int = Field(ge=0)

    @model_validator(mode="after")
    def validate_claims(self) -> TurnReview:
        if self.supported_claims > min(self.cited_claims, self.evidence_claims):
            raise ValueError("有支持引用的事实数不能超过引用事实或应举证事实数")
        if self.cited_claims > self.evidence_claims:
            raise ValueError("引用事实数不能超过应举证事实数")
        return self


class CaseReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    review_status: Literal["pending", "ai_assisted", "human_reviewed"] = "pending"
    reviewer: str | None = None
    answerable: bool = True
    turns: list[TurnReview] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_reviewer(self) -> CaseReview:
        if self.review_status == "human_reviewed" and (
            not self.reviewer or not self.reviewer.strip() or not self.turns
        ):
            raise ValueError("人工评分需要复核者和逐轮记录")
        return self


def semantic_summary(rows: Sequence[dict[str, object]]) -> dict[str, object]:
    """整题/整会话宏平均；引用支持和覆盖按事实数汇总。"""
    cases = [CaseReview.model_validate(row) for row in rows]
    reviewed = [case for case in cases if case.review_status == "human_reviewed"]
    answerable = [case for case in reviewed if case.answerable]
    unanswerable = [case for case in reviewed if not case.answerable]
    multi = [case for case in reviewed if len(case.turns) > 1]
    turns = [turn for case in reviewed for turn in case.turns]
    supported = sum(turn.supported_claims for turn in turns)
    cited = sum(turn.cited_claims for turn in turns)
    needed = sum(turn.evidence_claims for turn in turns)

    def correct_rate(group: Sequence[CaseReview]) -> float | None:
        return (
            sum(all(turn.correct for turn in case.turns) for case in group) / len(group)
            if group
            else None
        )

    return {
        "cases": len(cases),
        "reviewed": len(reviewed),
        "pending": len(cases) - len(reviewed),
        "answer_correctness": correct_rate(answerable),
        "multi_turn_success": correct_rate(multi),
        "no_answer_correct": correct_rate(unanswerable),
        "false_refusal": (
            sum(any(turn.refused for turn in case.turns) for case in answerable)
            / len(answerable)
            if answerable
            else None
        ),
        "citation_support": supported / cited if cited else None,
        "citation_coverage": supported / needed if needed else None,
        "denominators": {
            "cited_claims": cited,
            "evidence_claims": needed,
            "answerable": len(answerable),
            "unanswerable": len(unanswerable),
            "multi_turn": len(multi),
        },
        "final_gate": "pending_human_review"
        if not cases or len(reviewed) != len(cases)
        else "human_review_complete_thresholds_not_evaluated",
    }
