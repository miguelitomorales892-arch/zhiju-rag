"""报告保留未知分母、来源分层和输入绑定，不把自动分数转成人工通过。"""

import pytest
from evaluation.reporting import Measurement, summarize_series, validate_review_binding


def test_unknown_is_retained_and_negative_relevancy_not_clipped() -> None:
    rows = [Measurement(sample_id="a", status="measured", value=-0.5)]
    report = summarize_series(
        "answer_relevancy", ["a", "b"], rows, source="ai_assisted"
    )
    assert report["mean"] == -0.5
    assert report["unknown"] == 1 and report["coverage"] == 0.5
    assert report["acceptance"] == "not_evaluated"


def test_not_applicable_and_empty_series_are_not_perfect_scores() -> None:
    rows = [Measurement(sample_id="a", status="not_applicable", reason="pure refusal")]
    report = summarize_series("faithfulness", ["a"], rows, source="ai_assisted")
    assert (
        report["eligible"] == 0
        and report["coverage"] is None
        and report["mean"] is None
    )
    assert (
        summarize_series("faithfulness", [], [], source="ai_assisted")["mean"] is None
    )


def test_report_rejects_duplicate_foreign_and_out_of_range_scores() -> None:
    row = Measurement(sample_id="a", status="measured", value=0.5)
    for rows in (
        [row, row],
        [row.model_copy(update={"sample_id": "foreign"})],
        [row.model_copy(update={"value": -0.1})],
    ):
        with pytest.raises(ValueError):
            summarize_series("faithfulness", ["a"], rows, source="ai_assisted")


def test_measured_zero_is_not_missing_and_sources_cannot_mix() -> None:
    row = Measurement(sample_id="a", status="measured", value=0.0)
    assert summarize_series("ndcg", ["a"], [row], source="deterministic")["mean"] == 0.0
    with pytest.raises(ValueError):
        summarize_series("faithfulness", ["a"], [row], source="human_reviewed")


def test_manual_review_binds_reference_as_well_as_answer() -> None:
    inputs = {"question": "Q", "target": "A", "evidence": []}
    digest = validate_review_binding(inputs, "Reference")
    assert digest != validate_review_binding(inputs, "Changed reference")
    with pytest.raises(ValueError):
        validate_review_binding(inputs, "Changed reference", expected=digest)
