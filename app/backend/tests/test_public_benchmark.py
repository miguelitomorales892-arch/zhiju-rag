"""公开人工参考指标不能掩盖失败、否定答案或伪造证据。"""

from typing import Any

import pytest
from evaluation.public_benchmark import (
    binary_agreement,
    reference_metrics,
    validate_review,
)


def test_reference_aliases_strip_only_our_citations() -> None:
    result = reference_metrics("北京。[E1]", ["北京市", "北京"])
    assert result["exact_match"] == 1.0
    assert result["character_f1"] == 1.0
    assert reference_metrics("不是北京，而是南京。[E1]", ["北京"])["exact_match"] == 0.0
    assert reference_metrics("", ["北京"])["character_f1"] == 0.0
    assert reference_metrics("-37", ["37"])["exact_match"] == 0.0
    assert reference_metrics("3.7", ["37"])["exact_match"] == 0.0
    with pytest.raises(ValueError):
        reference_metrics("答案", [])


def test_missing_judgments_stay_in_accuracy_denominator() -> None:
    result = binary_agreement([True, False, True, False], [True, False, None, True])
    assert result["accuracy"] == 0.5
    assert result["missing"] == 1
    assert result["false_positive"] == 1
    assert result["accuracy_ci95"][0] < 0.5 < result["accuracy_ci95"][1]
    with pytest.raises(ValueError):
        binary_agreement([True], [])


def test_review_requires_literal_claims_and_actual_evidence() -> None:
    review: dict[str, Any] = {
        "correct": True,
        "refused": False,
        "reason": "与参考答案一致",
        "claims": [
            {
                "text": "默认值是37秒",
                "cited_ids": ["E1"],
                "supported": True,
                "quotes": [{"source_id": "E1", "text": "超时默认37秒"}],
            }
        ],
    }
    assert (
        validate_review(review, "默认值是37秒。[E1]", {"E1": "超时默认37秒。"})[
            "supported_claims"
        ]
        == 1
    )
    with pytest.raises(ValueError):
        validate_review(review, "默认值是37秒。[E1]", {"E1": "超时默认99秒。"})
    with pytest.raises(ValueError):
        validate_review(review, "默认值是99秒。[E1]", {"E1": "超时默认37秒。"})


def test_review_does_not_turn_id_existence_into_support() -> None:
    review: dict[str, Any] = {
        "correct": False,
        "refused": False,
        "reason": "缺乏支持",
        "claims": [
            {"text": "37秒", "cited_ids": ["E1"], "supported": False, "quotes": []}
        ],
    }
    assert (
        validate_review(review, "37秒[E1]", {"E1": "没有该数值"})["supported_claims"]
        == 0
    )
    review["claims"][0]["supported"] = True
    with pytest.raises(ValueError):
        validate_review(review, "37秒[E1]", {"E1": "没有该数值"})


def test_claim_cannot_borrow_another_sentences_citation() -> None:
    review = {
        "correct": False,
        "refused": False,
        "reason": "引用不对应",
        "claims": [
            {
                "text": "甲是37秒",
                "cited_ids": ["E2"],
                "supported": True,
                "quotes": [{"source_id": "E2", "text": "甲是37秒"}],
            }
        ],
    }
    with pytest.raises(ValueError, match="当前事实"):
        validate_review(
            review, "甲是37秒。[E1]乙是99秒。[E2]", {"E1": "甲是12秒", "E2": "甲是37秒"}
        )


def test_review_accepts_citations_at_the_end_of_literal_excerpt() -> None:
    review: dict[str, Any] = {
        "correct": True,
        "refused": False,
        "reason": "末尾引用包含在摘录内",
        "claims": [
            {
                "text": "默认37秒 [E1]。",
                "cited_ids": ["E1"],
                "supported": True,
                "quotes": [{"source_id": "E1", "text": "默认37秒"}],
            }
        ],
    }
    assert (
        validate_review(review, "默认37秒 [E1]。", {"E1": "默认37秒"})[
            "supported_claims"
        ]
        == 1
    )
    review["claims"][0]["text"] = "甲37秒 [E1]，乙99秒 [E2]。"
    review["claims"][0]["cited_ids"] = ["E1", "E2"]
    with pytest.raises(ValueError, match="当前事实"):
        validate_review(
            review, "甲37秒 [E1]，乙99秒 [E2]。", {"E1": "默认37秒", "E2": "乙99秒"}
        )
