"""评测分母、证据替代组和失败保留，不依赖模型文字。"""

import hashlib
import json
from pathlib import Path

import pytest
from evaluation.acceptance import evidence_score, latency_summary, semantic_summary


def test_evidence_requires_each_group_with_alternatives() -> None:
    groups = [["a:1", "b:2"], ["c:3"]]
    assert evidence_score(groups, ["b:2", "irrelevant"]) == (0.5, False)
    assert evidence_score(groups, ["b:2", "c:3"]) == (1.0, True)
    assert evidence_score([], []) == (None, None)
    assert evidence_score([["sixth"]], [str(i) for i in range(5)] + ["sixth"]) == (
        0.0,
        False,
    )


def test_latency_keeps_timeouts_and_rejects_nonfinite_values() -> None:
    result = latency_summary([10.0] * 19 + [60000.0], failures=1, timeouts=1)
    assert result["samples"] == 20
    assert result["p95_ms"] == 10.0
    assert result["max_ms"] == 60000.0
    assert result["failure_rate"] == 0.05
    with pytest.raises(ValueError):
        latency_summary([float("nan")], failures=0, timeouts=0)


def test_unreviewed_and_empty_claims_never_become_perfect_scores() -> None:
    result = semantic_summary([{"review_status": "pending"}])
    assert result["answer_correctness"] is None
    assert result["citation_support"] is None
    assert result["reviewed"] == 0
    assert result["final_gate"] == "pending_human_review"


def test_claim_denominators_and_complete_conversation_scoring() -> None:
    result = semantic_summary(
        [
            {
                "review_status": "human_reviewed",
                "reviewer": "reviewer-A",
                "answerable": True,
                "turns": [
                    {
                        "correct": True,
                        "refused": False,
                        "cited_claims": 2,
                        "supported_claims": 1,
                        "evidence_claims": 3,
                    },
                    {
                        "correct": False,
                        "refused": False,
                        "cited_claims": 1,
                        "supported_claims": 1,
                        "evidence_claims": 1,
                    },
                ],
            },
            {
                "review_status": "human_reviewed",
                "reviewer": "reviewer-A",
                "answerable": False,
                "turns": [
                    {
                        "correct": True,
                        "refused": True,
                        "cited_claims": 0,
                        "supported_claims": 0,
                        "evidence_claims": 0,
                    }
                ],
            },
        ]
    )
    assert result["answer_correctness"] == 0.0
    assert result["multi_turn_success"] == 0.0
    assert result["citation_support"] == pytest.approx(2 / 3)
    assert result["citation_coverage"] == 0.5
    assert result["no_answer_correct"] == 1.0
    assert result["false_refusal"] == 0.0


def test_invalid_human_counts_do_not_silently_produce_metrics() -> None:
    with pytest.raises(ValueError):
        semantic_summary(
            [
                {
                    "review_status": "human_reviewed",
                    "reviewer": "A",
                    "answerable": True,
                    "turns": [
                        {
                            "correct": True,
                            "refused": False,
                            "cited_claims": 1,
                            "supported_claims": 2,
                            "evidence_claims": 1,
                        }
                    ],
                }
            ]
        )


def test_one_retrieved_source_may_cover_more_than_five_evidence_groups() -> None:
    from evaluation.run_acceptance import score_sources

    turn = {
        "evidence_groups": [[{"source_id": "guide", "quote": str(i)}] for i in range(6)]
    }
    assert score_sources(turn, [{"filename": "guide.md", "text": "012345"}]) == (
        1.0,
        True,
    )


def test_candidate_fixture_sources_splits_and_cross_document_labels() -> None:
    directory = Path(__file__).parent / "fixtures/s15"
    sources = {
        row["id"]: row
        for row in json.loads((directory / "corpus.json").read_text(encoding="utf-8"))[
            "documents"
        ]
    }
    cases = json.loads((directory / "cases.json").read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 200 and len({case["id"] for case in cases}) == 200
    assert sum(case["split"] == "dev" for case in cases) == 100
    for source in sources.values():
        assert hashlib.sha256(source["text"].encode()).hexdigest() == source["sha256"]
    for case in cases:
        for turn in case["turns"]:
            ids = set()
            for group in turn["evidence_groups"]:
                assert group
                for evidence in group:
                    source = sources[evidence["source_id"]]
                    assert source["split"] == case["split"]
                    assert evidence["quote"] in source["text"]
                    ids.add(source["id"])
            if case["category"] == "cross_document":
                assert len(ids) >= 2, case["id"]


def test_failed_retrieval_run_cannot_be_overwritten(tmp_path: Path) -> None:
    import httpx
    from evaluation.run_acceptance import run_suite

    existing = tmp_path / "retrieval.jsonl"
    existing.write_text("preserved partial run", encoding="utf-8")
    fixture = tmp_path / "cases.json"
    fixture.write_text('{"cases":[]}', encoding="utf-8")

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("No request allowed when overwriting a partial run")

    with httpx.Client(
        base_url="https://example.test", transport=httpx.MockTransport(forbidden)
    ) as client:
        with pytest.raises(ValueError, match="拒绝覆盖"):
            run_suite(client, {}, {}, fixture, tmp_path)
    assert existing.read_text(encoding="utf-8") == "preserved partial run"
