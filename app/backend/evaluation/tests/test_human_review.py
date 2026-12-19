"""人工复核必须绑定原始输入，保留未评分母并以事实数统计引用。"""

from typing import Any

import pytest
from evaluation.human_review import review_template, summarize_reviews


def rows() -> list[dict[str, Any]]:
    return [
        {
            "case_id": "case",
            "turn": i,
            "stratum": "business",
            "reference": "A was launched in 2020.",
            "inputs": {
                "question": f"Question {i}",
                "target": "2020 [E1]",
                "evidence": [{"id": "E1", "text": "A was launched in 2020."}],
            },
        }
        for i in range(2)
    ]


def reviewed(row: dict[str, Any], claims: int = 1) -> dict[str, Any]:
    return {
        **row,
        "status": "human_reviewed",
        "reviewer": "reviewer-a",
        "reviewed_on": "2026-11-06",
        "rationale": "核对全部版本条件及参考要点。",
        "corpus_answerable": True,
        "context_answerable": True,
        "response_type": "answer",
        "correct": True,
        "required_points": 2,
        "covered_points": 2,
        "claims": [
            {
                "text": f"fact {i}",
                "needs_evidence": True,
                "citation_ids": ["E1"],
                "supported": i == 0,
                "rationale": "核对本事实实际引用的来源。",
            }
            for i in range(claims)
        ],
    }


def test_pending_keeps_fixed_denominators_and_multiturn_is_not_turn_average() -> None:
    prepared = rows()
    template = review_template(prepared)
    result = summarize_reviews(prepared, [reviewed(template[0], 3)])
    group = result["strata"]["business"]
    assert group["turns"] == 2 and group["reviewed_turns"] == 1
    assert group["review_coverage"] == 0.5
    assert group["multi_turn_success"] is None
    assert group["citation_support"] == pytest.approx(1 / 3)
    assert result["acceptance"] == "pending_human_review"


def test_changed_reference_duplicates_and_ai_reviews_do_not_pass() -> None:
    prepared = rows()
    review = reviewed(review_template(prepared)[0])
    with pytest.raises(ValueError, match="重复"):
        summarize_reviews(prepared, [review, review])
    prepared[0]["reference"] = "changed"
    with pytest.raises(ValueError, match="复核"):
        summarize_reviews(prepared, [review])
    review = reviewed(review_template(prepared)[0])
    review["status"] = "ai_assisted"
    result = summarize_reviews(prepared, [review])
    assert result["strata"]["business"]["reviewed_turns"] == 0


def test_whole_case_correctness_and_completeness_are_distinct() -> None:
    prepared = rows()
    reviews = [reviewed(r) for r in review_template(prepared)]
    reviews[1]["correct"] = False
    reviews[1]["covered_points"] = 1
    result = summarize_reviews(prepared, reviews)["strata"]["business"]
    assert result["answer_correctness"] == 0
    assert result["multi_turn_success"] == 0
    assert result["point_coverage"] == 0.75
    assert result["citation_support"] == 1


def test_retrieved_evidence_cannot_be_claimed_as_an_inline_citation() -> None:
    prepared = rows()
    prepared[0]["inputs"]["target"] = "2020"
    review = reviewed(review_template(prepared)[0])
    with pytest.raises(ValueError, match="实际引用"):
        summarize_reviews(prepared, [review])


def test_correct_multiturn_requires_evidence_support() -> None:
    prepared = rows()
    reviews = [reviewed(row, claims=2) for row in review_template(prepared)]
    result = summarize_reviews(prepared, reviews)["strata"]["business"]
    assert result["answer_correctness"] == 1
    assert result["multi_turn_success"] == 0


def test_citation_support_includes_optional_citations() -> None:
    prepared = rows()
    review = reviewed(review_template(prepared)[0], claims=2)
    review["claims"][1]["needs_evidence"] = False
    result = summarize_reviews(prepared, [review])["strata"]["business"]
    assert result["citation_support"] == 0.5
    assert result["citation_coverage"] == 1
