"""排序评测的手算案例；防止重复片段抬高文档级分数。"""

import math

import pytest
from evaluation.ranking import rank_metrics


def test_rank_quality_distinguishes_order_and_coverage() -> None:
    result = rank_metrics({"a": 2, "b": 1}, ["x", "b", "a"], k=3)
    assert result["recall"] == 1.0
    assert result["mrr"] == 0.5
    assert result["ndcg"] == pytest.approx(
        (1 / math.log2(3) + 1.5) / (3 + 1 / math.log2(3))
    )
    assert result["unjudged"] == 1


def test_duplicate_chunks_count_as_one_document_before_cutoff() -> None:
    result = rank_metrics({"a": 1, "b": 1}, ["a", "a", "b"], k=2)
    assert result["ndcg"] == 1.0
    assert result["recall"] == 1.0


def test_empty_retrieval_is_zero_but_no_positive_gold_is_not_applicable() -> None:
    assert rank_metrics({"a": 1}, [])["ndcg"] == 0.0
    assert rank_metrics({}, ["a"])["ndcg"] is None
    assert rank_metrics({"a": 0}, ["a"])["recall"] is None


@pytest.mark.parametrize(
    "grades,ranked,k",
    [
        ({"a": -1}, [], 5),
        ({"a": True}, [], 5),
        ({"": 1}, [], 5),
        ({"a": 1}, [""], 5),
        ({"a": 1}, [], 0),
    ],
)
def test_invalid_judgments_are_rejected(
    grades: dict[str, int], ranked: list[str], k: int
) -> None:
    with pytest.raises(ValueError):
        rank_metrics(grades, ranked, k=k)
