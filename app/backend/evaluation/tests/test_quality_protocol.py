"""验证评价维度、分母与标注来源，全部离线。"""

import pytest
from evaluation.quality_protocol import (
    MetricResult,
    ResponseAnnotation,
    case_fingerprint,
    refusal_metrics,
    summarize_metric,
)
from pydantic import ValidationError


def test_unknown_and_inapplicable_do_not_become_passes() -> None:
    rows = [
        MetricResult(status="measured", value=0.5, reason="部分支持"),
        MetricResult(status="unknown", reason="请求失败"),
        MetricResult(status="not_applicable", reason="纯拒答"),
    ]
    result = summarize_metric(rows)
    assert result == {
        "total": 3,
        "measured": 1,
        "unknown": 1,
        "not_applicable": 1,
        "eligible": 2,
        "coverage": 0.5,
        "measured_mean": 0.5,
        "source": "ai_assisted",
        "acceptance": "not_evaluated",
    }
    empty = summarize_metric([rows[2]])
    assert empty["coverage"] is None and empty["measured_mean"] is None
    with pytest.raises(ValueError, match="来源"):
        summarize_metric(
            [
                rows[0],
                MetricResult(
                    status="measured",
                    value=1.0,
                    reason="人工核对",
                    source="human_reviewed",
                ),
            ]
        )


@pytest.mark.parametrize(
    "data",
    [
        {"status": "unknown", "value": 1.0, "reason": "无证据"},
        {"status": "measured", "reason": "无数值"},
        {"status": "measured", "value": float("nan"), "reason": "非法"},
        {"status": "not_applicable", "reason": " "},
    ],
)
def test_invalid_metric_is_rejected(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        MetricResult.model_validate(data)


def test_reasonable_context_refusal_does_not_hide_retrieval_gap() -> None:
    annotation = ResponseAnnotation(
        input_sha256="a" * 64,
        response_kind="pure_refusal",
        source="ai_assisted",
        reviewer="offline-review",
        reason="资料未给所需事实",
        corpus_answerable=True,
        context_answerable=False,
    )
    result = refusal_metrics(annotation)
    assert result["context_decision_match"].value == 1.0
    assert result["corpus_false_refusal"].value == 1.0
    assert result["retrieval_gap"].value == 1.0
    assert all(metric.source == "ai_assisted" for metric in result.values())
    mixed = annotation.model_copy(update={"response_kind": "mixed"})
    assert refusal_metrics(mixed)["context_decision_match"].status == "unknown"


def test_unreviewed_labels_cannot_make_a_decision() -> None:
    with pytest.raises(ValidationError):
        ResponseAnnotation(input_sha256="a" * 64, response_kind="pure_refusal")
    unknown = ResponseAnnotation(input_sha256="a" * 64)
    assert all(
        metric.status == "unknown" for metric in refusal_metrics(unknown).values()
    )


def test_fingerprint_binds_all_inputs_but_not_gold() -> None:
    case = {"question": "Q", "target": "A", "evidence": [{"id": "E1", "text": "E"}]}
    digest = case_fingerprint(case)
    assert case_fingerprint({**case, "gold": True}) == digest
    assert case_fingerprint({**case, "question": "Q2"}) != digest
    assert case_fingerprint({**case, "target": "B"}) != digest
    assert case_fingerprint({**case, "evidence": []}) != digest


@pytest.mark.parametrize(
    "change",
    [
        {"target": " "},
        {"question": None},
        {"evidence": "not-a-list"},
        {"evidence": [{"text": ""}]},
    ],
)
def test_invalid_inputs_cannot_be_marked_inapplicable(
    change: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        case_fingerprint({"question": "Q", "target": "A", "evidence": [], **change})


def test_context_cannot_be_sufficient_when_scoped_corpus_is_not() -> None:
    with pytest.raises(ValidationError):
        ResponseAnnotation(
            input_sha256="a" * 64,
            source="human_reviewed",
            reviewer="reviewer",
            reason="同一授权库和版本",
            corpus_answerable=False,
            context_answerable=True,
        )
