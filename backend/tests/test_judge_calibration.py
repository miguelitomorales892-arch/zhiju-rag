"""校准输入不泄露标签；部分支持或遗漏事实不能伪装为完整支持。"""

from typing import Any

import pytest
from evaluation.judge_calibration import build_judge_payload, validate_judgment


def example() -> dict[str, Any]:
    return {
        "question": "什么时间？",
        "response_context": "甲在2020年成立，乙没有成立。",
        "target": "甲在2020年成立，乙没有成立。[1]",
        "evidence": [{"id": "E1", "text": "甲在2020年成立。"}],
        "gold": False,
        "human_labels": ["secret-gold"],
        "automatic_score": 0.0,
    }


def judgment() -> dict[str, Any]:
    return {
        "supported": False,
        "reason": "第二项没有证据",
        "claims": [
            {
                "text": "甲在2020年成立",
                "supported": True,
                "quotes": [{"source_id": "E1", "text": "甲在2020年成立"}],
            },
            {"text": "乙没有成立", "supported": False, "quotes": []},
        ],
    }


def test_payload_contains_context_but_never_human_or_model_labels() -> None:
    payload = build_judge_payload(example())
    assert set(payload) == {"question", "response_context", "target", "evidence"}
    assert "2020" in payload["response_context"]
    assert "gold" not in str(payload)


def test_partial_support_is_false_and_all_facts_must_be_covered() -> None:
    payload = build_judge_payload(example())
    review = judgment()
    assert validate_judgment(review, payload)["supported"] is False
    review["claims"].pop()
    with pytest.raises(ValueError, match="遗漏"):
        validate_judgment(review, payload)


def test_fabricated_quote_or_overall_verdict_is_rejected() -> None:
    payload = build_judge_payload(example())
    review = judgment()
    review["supported"] = True
    with pytest.raises(ValueError, match="整体"):
        validate_judgment(review, payload)
    review = judgment()
    review["claims"][0]["quotes"][0]["text"] = "不存在的原文"
    with pytest.raises(ValueError, match="原文"):
        validate_judgment(review, payload)


def test_omitted_negation_and_numeric_sign_are_detected() -> None:
    payload = build_judge_payload(
        {
            **example(),
            "target": "温度为-37度。",
            "evidence": [{"id": "E1", "text": "温度为37度。"}],
        }
    )
    review = {
        "supported": True,
        "reason": "错误遗漏负号",
        "claims": [
            {
                "text": "温度为",
                "supported": True,
                "quotes": [{"source_id": "E1", "text": "温度为"}],
            },
            {
                "text": "37度",
                "supported": True,
                "quotes": [{"source_id": "E1", "text": "37度"}],
            },
        ],
    }
    with pytest.raises(ValueError, match="遗漏"):
        validate_judgment(review, payload)


def test_terminal_period_can_be_omitted_but_decimal_point_cannot() -> None:
    payload = build_judge_payload(
        {
            **example(),
            "target": "Value 3.7.",
            "evidence": [{"id": "E1", "text": "Value 3.7."}],
        }
    )
    review = {
        "supported": True,
        "reason": "exact",
        "claims": [
            {
                "text": "Value 3.7",
                "supported": True,
                "quotes": [{"source_id": "E1", "text": "Value 3.7"}],
            }
        ],
    }
    assert validate_judgment(review, payload)["supported"] is True
    review["claims"] = [
        {"text": text, "supported": True, "quotes": [{"source_id": "E1", "text": text}]}
        for text in ("Value 3", "7")
    ]
    with pytest.raises(ValueError, match="遗漏"):
        validate_judgment(review, payload)
