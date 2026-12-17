"""冻结产品题集的隔离、证据绑定和真实输出适配。"""

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from evaluation.product_benchmark import (
    load_bundle,
    prepare_records,
    question_request,
    score_record,
)


def bundle_file(root: Path) -> Path:
    (root / "corpus").mkdir()
    content = "# Example\nA was launched in 2020.\n"
    (root / "corpus/a.md").write_bytes(content.encode("utf-8"))
    bundle = {
        "id": "test-v1",
        "purpose": "development",
        "documents": [
            {
                "id": "a",
                "path": "corpus/a.md",
                "group": "test",
                "sha256": hashlib.sha256(content.encode()).hexdigest(),
            }
        ],
        "cases": [
            {
                "id": "c",
                "group": "test",
                "stratum": "business",
                "label_source": "ai_assisted",
                "turns": [
                    {
                        "question": "When was A launched?",
                        "reference": "SECRET_GOLD",
                        "qrels": {"a": 1},
                        "evidence": [{"document": "a", "quote": "2020"}],
                    }
                ],
            }
        ],
    }
    path = root / "bundle.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    return path


def test_question_request_uses_allowlist_and_requires_multiturn_session(
    tmp_path: Path,
) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    case = bundle.cases[0]
    body = question_request(case, 0, "kb", {"a": "gen"})
    assert "SECRET_GOLD" not in json.dumps(body)
    assert "qrels" not in body and "evidence" not in body
    assert body["question"] == case.turns[0].question
    case.turns.append(case.turns[0])
    with pytest.raises(ValueError, match="会话"):
        question_request(case, 0, "kb", {"a": "gen"})
    with pytest.raises(ValueError, match="会话"):
        question_request(case, 1, "kb", {"a": "gen"})


@pytest.mark.parametrize("change", ["path", "hash", "evidence", "qrels", "duplicate"])
def test_invalid_frozen_bundle_fails_before_calls(tmp_path: Path, change: str) -> None:
    path = bundle_file(tmp_path)
    data = json.loads(path.read_text())
    if change == "path":
        data["documents"][0]["path"] = "../outside.md"
    elif change == "hash":
        data["documents"][0]["sha256"] = "0" * 64
    elif change == "evidence":
        data["cases"][0]["turns"][0]["evidence"][0]["quote"] = "absent"
    elif change == "qrels":
        data["cases"][0]["turns"][0]["qrels"] = {"other": 1}
    else:
        data["cases"].append(data["cases"][0])
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        load_bundle(path)


def result() -> dict[str, Any]:
    return {
        "http_status": 200,
        "failure": None,
        "answer": {"answer": "A was launched in 2020.", "status": "answered"},
        "sources": [{"generation_id": "g", "text": "A was launched in 2020."}],
    }


def test_score_record_maps_actual_generation_and_never_invents_review(
    tmp_path: Path,
) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    row = score_record(bundle.cases[0], 0, result(), {"g": "a"})
    assert row["context_ranking"]["ndcg"] == 1.0
    assert row["retrieval_ranking"] is None
    assert row["annotation"]["response_kind"] == "unknown"
    assert row["annotation"]["source"] == "unreviewed"
    assert "SECRET_GOLD" not in json.dumps(row["inputs"])
    with pytest.raises(ValueError, match="代次"):
        score_record(bundle.cases[0], 0, result(), {})


def test_failed_answer_or_retrieval_remains_unknown(tmp_path: Path) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    raw = result()
    raw["failure"] = "timeout"
    row = score_record(bundle.cases[0], 0, raw, {"g": "a"})
    assert row["status"] == "unknown" and row["inputs"] is None
    row = score_record(
        bundle.cases[0], 0, result(), {"g": "a"}, retrieval={"failure": "timeout"}
    )
    assert row["retrieval_ranking"] is None
    row = score_record(
        bundle.cases[0],
        0,
        result(),
        {"g": "a"},
        retrieval={"failure": None, "results": []},
    )
    assert row["retrieval_ranking"]["ndcg"] == 0.0


def test_multiturn_uses_actual_history_only_in_judge_input(tmp_path: Path) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    case = bundle.cases[0]
    case.turns.append(
        case.turns[0].model_copy(update={"question": "What year was that?"})
    )
    with pytest.raises(ValueError, match="历史"):
        score_record(case, 1, result(), {"g": "a"})
    row = score_record(case, 1, result(), {"g": "a"}, history=[result()])
    assert "When was A launched?" in row["inputs"]["question"]
    assert "SECRET_GOLD" not in row["inputs"]["question"]


def test_preparation_retains_missing_cases_and_rejects_duplicate_or_unknown_rows(
    tmp_path: Path,
) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    prepared = prepare_records(bundle, [], {"g": "a"})
    assert (
        prepared[0]["status"] == "unknown" and prepared[0]["failure"] == "not_collected"
    )
    row = {"case_id": "c", "turn": 0, "raw": result()}
    prepared = prepare_records(bundle, [row], {"g": "a"})
    assert prepared[0]["status"] == "prepared"
    with pytest.raises(ValueError):
        prepare_records(bundle, [row, row], {"g": "a"})
    with pytest.raises(ValueError):
        prepare_records(bundle, [{**row, "case_id": "unknown"}], {"g": "a"})
    with pytest.raises(ValueError):
        prepare_records(bundle, [row], {"g": "unknown-document"})


def test_short_reference_is_preserved_but_not_sent_to_factual_metric(
    tmp_path: Path,
) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    case = bundle.cases[0]
    case.turns[0] = case.turns[0].model_copy(
        update={"reference_format": "short_answer"}
    )
    row = score_record(case, 0, result(), {"g": "a"})
    assert row["reference"] == "SECRET_GOLD" and row["factual_reference"] is None


@pytest.mark.parametrize("previous", [None, {"failure": "timeout"}])
def test_incomplete_history_keeps_current_unknown_and_other_cases(
    tmp_path: Path, previous: dict[str, Any] | None
) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    case = bundle.cases[0]
    bundle.cases.append(case.model_copy(deep=True, update={"id": "other"}))
    case.turns.append(case.turns[0])
    records = [
        {"case_id": "c", "turn": 1, "raw": result()},
        {"case_id": "other", "turn": 0, "raw": result()},
    ]
    if previous is not None:
        records.append({"case_id": "c", "turn": 0, "raw": previous})
    rows = prepare_records(bundle, records, {"g": "a"})
    assert len(rows) == 3
    assert rows[1]["status"] == "unknown" and rows[1]["inputs"] is None
    assert rows[1]["failure"] == "incomplete_history"
    assert rows[2]["status"] == "prepared"


def test_preparation_keeps_retrieval_variants_separate(tmp_path: Path) -> None:
    bundle = load_bundle(bundle_file(tmp_path))
    rows = prepare_records(
        bundle,
        [
            {
                "case_id": "c",
                "turn": 0,
                "raw": result(),
                "retrieval_variants": {
                    "vector": {"results": []},
                    "rerank": {"results": [{"generation_id": "g"}]},
                    "failed": {"failure": "timeout"},
                },
            }
        ],
        {"g": "a"},
    )
    assert rows[0]["retrieval_ranking"] is None
    assert rows[0]["retrieval_variants"]["vector"]["recall"] == 0
    assert rows[0]["retrieval_variants"]["rerank"]["recall"] == 1
    assert rows[0]["retrieval_variants"]["failed"] is None
