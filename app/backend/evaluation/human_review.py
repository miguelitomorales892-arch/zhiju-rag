"""人工逐轮/逐事实复核与离线回填；来源声明不能替代真实人工工作。"""

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evaluation.reporting import validate_review_binding


class ClaimReview(BaseModel):
    """每条事实只能以其自身引用判断支持，不借用其他未引用的材料。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1)
    needs_evidence: bool
    citation_ids: list[str]
    supported: bool
    rationale: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_support(self) -> Self:
        if self.supported and not self.citation_ids:
            raise ValueError("有效引用支持必须提供引用ID")
        if any(not item.strip() for item in self.citation_ids):
            raise ValueError("引用ID不能为空")
        return self


class HumanReview(BaseModel):
    """pending不携带猜测结论；完整人审同时绑定问题、原回答、引用证据及参考。"""

    model_config = ConfigDict(extra="forbid", strict=True)
    case_id: str
    turn: int = Field(ge=0)
    binding_sha256: str | None
    status: Literal["pending", "ai_assisted", "human_reviewed"] = "pending"
    reviewer: str | None = None
    reviewed_on: str | None = None
    rationale: str | None = None
    corpus_answerable: bool | None = None
    context_answerable: bool | None = None
    response_type: Literal["answer", "pure_refusal", "mixed"] | None = None
    correct: bool | None = None
    required_points: int | None = Field(default=None, ge=0)
    covered_points: int | None = Field(default=None, ge=0)
    claims: list[ClaimReview] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_completion(self) -> Self:
        if self.corpus_answerable is False and self.context_answerable is True:
            raise ValueError("同一范围的库不可答与上下文可答相矛盾")
        if self.status == "pending":
            if self.correct is not None or self.claims:
                raise ValueError("待复核记录不能附带最终结论")
            return self
        if not all(
            x and x.strip() for x in (self.reviewer, self.rationale, self.reviewed_on)
        ):
            raise ValueError("复核必须记录人员/AI、日期和依据")
        date.fromisoformat(self.reviewed_on or "")
        if any(
            x is None
            for x in (
                self.binding_sha256,
                self.corpus_answerable,
                self.context_answerable,
                self.response_type,
                self.correct,
                self.required_points,
                self.covered_points,
            )
        ):
            raise ValueError("完成复核必须填全逐轮判断")
        if self.required_points is not None and self.covered_points is not None:
            if self.covered_points > self.required_points:
                raise ValueError("覆盖要点数不能超过必要要点数")
            if self.corpus_answerable and self.required_points == 0:
                raise ValueError("可答题必须有必要参考要点")
        return self


def _index(
    prepared: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, int], Mapping[str, Any]]:
    indexed: dict[tuple[str, int], Mapping[str, Any]] = {}
    for row in prepared:
        key = (row["case_id"], row["turn"])
        if not isinstance(key[0], str) or type(key[1]) is not int or key in indexed:
            raise ValueError("冻结输入ID无效或重复")
        indexed[key] = row
    return indexed


def review_template(prepared: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """模板不填充任何人工结论；无有效回答的行不能伪造复核绑定。"""
    return [
        HumanReview(
            case_id=key[0],
            turn=key[1],
            binding_sha256=validate_review_binding(row["inputs"], row["reference"])
            if row.get("inputs")
            else None,
        ).model_dump()
        for key, row in _index(prepared).items()
    ]


def _summary(
    expected: Mapping[tuple[str, int], Mapping[str, Any]],
    reviews: Mapping[tuple[str, int], HumanReview],
) -> dict[str, Any]:
    reviewed = {
        key: r
        for key, r in reviews.items()
        if key in expected and r.status == "human_reviewed"
    }
    cases = {key[0] for key in expected}
    complete: dict[str, list[HumanReview]] = {}
    for case in cases:
        keys = [key for key in expected if key[0] == case]
        if all(key in reviewed for key in keys):
            complete[case] = [reviewed[key] for key in keys]
    answered = [rs for rs in complete.values() if all(r.corpus_answerable for r in rs)]
    no_answer = [
        rs for rs in complete.values() if all(not r.corpus_answerable for r in rs)
    ]
    multi = [rs for rs in complete.values() if len(rs) > 1]

    def rate(group: Sequence[Sequence[HumanReview]]) -> float | None:
        return (
            sum(all(r.correct for r in rs) for rs in group) / len(group)
            if group
            else None
        )

    claims = [claim for r in reviewed.values() for claim in r.claims]
    cited_claims = [c for c in claims if c.citation_ids]
    evidence_claims = [c for c in claims if c.needs_evidence]
    multi_passed = sum(
        all(
            r.correct and all(c.supported for c in r.claims if c.needs_evidence)
            for r in rs
        )
        for rs in multi
    )
    required = sum(r.required_points or 0 for r in reviewed.values())
    covered = sum(r.covered_points or 0 for r in reviewed.values())
    answerable_turns = [r for r in reviewed.values() if r.corpus_answerable]
    decisions = [r for r in reviewed.values() if r.response_type != "mixed"]
    return {
        "turns": len(expected),
        "reviewed_turns": len(reviewed),
        "pending_turns": len(expected) - len(reviewed),
        "review_coverage": len(reviewed) / len(expected) if expected else None,
        "cases": len(cases),
        "reviewed_cases": len(complete),
        "answer_correctness": rate(answered),
        "no_answer_correct": rate(no_answer),
        "multi_turn_success": multi_passed / len(multi) if multi else None,
        "false_refusal": sum(
            any(r.response_type == "pure_refusal" for r in rs) for rs in answered
        )
        / len(answered)
        if answered
        else None,
        "citation_support": sum(c.supported for c in cited_claims) / len(cited_claims)
        if cited_claims
        else None,
        "citation_coverage": sum(c.supported for c in evidence_claims)
        / len(evidence_claims)
        if evidence_claims
        else None,
        "point_coverage": covered / required if required else None,
        "complete_case_rate": sum(
            all(r.covered_points == r.required_points for r in rs) for rs in answered
        )
        / len(answered)
        if answered
        else None,
        "context_decision_match": sum(
            (r.response_type == "answer" and r.context_answerable)
            or (r.response_type == "pure_refusal" and not r.context_answerable)
            for r in decisions
        )
        / len(decisions)
        if decisions
        else None,
        "retrieval_gap": sum(not r.context_answerable for r in answerable_turns)
        / len(answerable_turns)
        if answerable_turns
        else None,
        "denominators": {
            "answerable_cases": len(answered),
            "unanswerable_cases": len(no_answer),
            "multi_turn_cases": len(multi),
            "cited_claims": len(cited_claims),
            "evidence_claims": len(evidence_claims),
            "required_points": required,
            "context_decisions": len(decisions),
            "mixed_decisions_unknown": len(reviewed) - len(decisions),
        },
        "mixed_answerability_cases": sum(
            not all(r.corpus_answerable for r in rs)
            and not all(not r.corpus_answerable for r in rs)
            for rs in complete.values()
        ),
    }


def summarize_reviews(
    prepared: Sequence[Mapping[str, Any]], reviews: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """回填验证后按数据层报告；缺失、AI和未完成记录始终保留为待人工复核。"""
    expected = _index(prepared)
    indexed: dict[tuple[str, int], HumanReview] = {}
    for supplied in reviews:
        review = HumanReview.model_validate(supplied)
        key = (review.case_id, review.turn)
        if key not in expected or key in indexed:
            raise ValueError("复核ID超出冻结范围或重复")
        row = expected[key]
        if review.status != "pending":
            if not row.get("inputs"):
                raise ValueError("无实际回答不能填完成复核")
            validate_review_binding(
                row["inputs"], row["reference"], expected=review.binding_sha256
            )
            target = row["inputs"]["target"]
            # 只核验回答确实出现标记，逐事实的引用归属及语义支持由复核者判断。
            if any(
                f"[{key}]" not in target
                for c in review.claims
                for key in c.citation_ids
            ):
                raise ValueError("事实引用ID必须是原回答的实际引用")
            source_ids = {s.get("id") for s in row["inputs"]["evidence"]}
            if any(
                c.supported and not set(c.citation_ids).issubset(source_ids)
                for c in review.claims
            ):
                raise ValueError("有效引用支持不能指向不存在的来源ID")
        indexed[key] = review
    strata = {row["stratum"] for row in expected.values()}
    pending = sum(
        key not in indexed or indexed[key].status != "human_reviewed"
        for key in expected
    )
    return {
        "source": "human_reviewed",
        "acceptance": "pending_human_review"
        if pending or not expected
        else "human_review_complete_thresholds_not_evaluated",
        "strata": {
            stratum: _summary(
                {k: r for k, r in expected.items() if r["stratum"] == stratum}, indexed
            )
            for stratum in sorted(strata)
        },
        "warning": "来源是复核者声明，程序不认证真人身份；均值不等于全量验收。",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("prepared", type=Path)
    parser.add_argument("--reviews", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    data = json.loads(args.prepared.read_text(encoding="utf-8"))
    prepared = data["rows"] if isinstance(data, dict) else data
    result = (
        summarize_reviews(
            prepared, json.loads(args.reviews.read_text(encoding="utf-8"))
        )
        if args.reviews
        else review_template(prepared)
    )
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)


if __name__ == "__main__":
    main()
