"""修复后合成验证数据的静态契约；不把样本校验冒充模型或执行器验证。"""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

DATA = (
    Path(__file__).resolve().parents[1] / "examples/reference-context-validation.json"
)
CATEGORIES = {
    "local_antecedent",
    "non_anaphoric_reference",
    "history_followup",
    "missing_context_or_evidence",
    "multiple_subjects",
    "topic_switch",
    "scope_change",
    "version_conditions",
}
INPUT_FIELDS = {"question", "evidence", "conversation", "history", "scope_changed"}
ANNOTATION_FIELDS = {"id", "category", "group_id", "split", "reference", "provenance"}


def test_reference_validation_dataset_exists() -> None:
    assert DATA.is_file(), "需要先准备独立的新场景数据文件，不能自动回退到旧AS开发题"


@pytest.fixture(scope="module")
def cases() -> list[dict[str, Any]]:
    # JSON 是动态边界，以下测试逐层校验类型和允许字段，不将注解当运行时验证。
    value: Any = json.loads(DATA.read_text(encoding="utf-8"))
    assert isinstance(value, list) and all(isinstance(case, dict) for case in value)
    return value


def test_categories_and_provenance_are_explicit(cases: list[dict[str, Any]]) -> None:
    assert len(cases) == 24
    assert Counter(case["category"] for case in cases) == {
        category: 3 for category in CATEGORIES
    }
    assert len({case["id"] for case in cases}) == 24
    assert len({case["question"] for case in cases}) == 24
    for case in cases:
        assert case["id"].startswith("RC-")
        assert case["split"] == "post_repair_validation"
        assert all(
            part in case["group_id"] for part in ("doc:", "|topic:", "|template:")
        )
        provenance = case["provenance"]
        assert set(provenance) == {"kind", "path", "note"}
        assert provenance["kind"] == "synthetic_technical_specification"
        assert provenance["path"].startswith("inline:")
        assert "非盲测" in provenance["note"] and "非最终验收" in provenance["note"]


def test_runtime_inputs_keep_annotations_separate(cases: list[dict[str, Any]]) -> None:
    for case in cases:
        assert set(case) == INPUT_FIELDS | ANNOTATION_FIELDS, case["id"]
        assert isinstance(case["question"], str) and case["question"].strip()
        assert type(case["conversation"]) is bool
        assert type(case["scope_changed"]) is bool
        assert isinstance(case["history"], list)
        assert all(isinstance(item, str) and item.strip() for item in case["history"])
        if not case["conversation"]:
            assert not case["history"] and not case["scope_changed"]
        evidence = case["evidence"]
        assert isinstance(evidence, list) and len(evidence) <= 5
        assert len({item["text"] for item in evidence}) == len(evidence)
        assert sum(len(item["text"]) for item in evidence) <= 6000
        for index, item in enumerate(evidence, 1):
            assert set(item) == {"id", "filename", "text"}
            assert item["id"] == f"E{index}"
            assert isinstance(item["filename"], str) and item["filename"]
            assert item["text"].startswith(
                (
                    "合成技术规范，仅用于评测",
                    "Synthetic technical specification for evaluation",
                )
            )
        # 只声明数据分区；执行器必须另测白名单，不能把整份case直接传给模型。
        assert not (INPUT_FIELDS & ANNOTATION_FIELDS)


def test_references_bind_facts_choices_and_citations(
    cases: list[dict[str, Any]],
) -> None:
    for case in cases:
        reference = case["reference"]
        assert set(reference) == {
            "status",
            "target",
            "required_facts",
            "clarification_options",
            "forbidden_claims",
            "support_labels",
            "expected_reference_status",
            "expected_model_calls",
        }
        assert reference["status"] in {
            "answered",
            "needs_clarification",
            "insufficient_evidence",
        }
        assert reference["expected_reference_status"] in {
            None,
            "candidate",
            "missing",
            "scope_changed",
            "limited",
        }
        assert type(reference["expected_model_calls"]) is int
        assert reference["expected_model_calls"] in (0, 1)
        for name in (
            "required_facts",
            "forbidden_claims",
            "support_labels",
            "clarification_options",
        ):
            assert isinstance(reference[name], list)
            assert all(isinstance(item, str) and item for item in reference[name])
        assert reference["required_facts"] and reference["forbidden_claims"]
        assert set(reference["support_labels"]) <= {
            item["id"] for item in case["evidence"]
        }
        options = reference["clarification_options"]
        assert not options or 2 <= len(options) <= 4
        assert len({option.casefold() for option in options}) == len(options)
        sources = [case["question"], *(item["text"] for item in case["evidence"])]
        if not case["scope_changed"]:
            sources.extend(case["history"])
        assert all(any(option in source for source in sources) for option in options)
        if reference["status"] == "answered":
            assert reference["target"] and reference["support_labels"] and not options
        elif reference["status"] == "needs_clarification":
            assert reference["target"] is None
        else:
            assert reference["target"] and not options


def test_dataset_contains_context_and_empty_search_counterexamples(
    cases: list[dict[str, Any]],
) -> None:
    assert {case["reference"]["expected_reference_status"] for case in cases} == {
        None,
        "candidate",
        "missing",
        "scope_changed",
        "limited",
    }
    assert any(
        case["history"] and case["category"] == "local_antecedent" for case in cases
    )
    assert any(case["history"] and case["scope_changed"] for case in cases)
    assert any(not case["conversation"] for case in cases)
    assert any(case["conversation"] and not case["history"] for case in cases)
    limited = [
        case
        for case in cases
        if case["reference"]["expected_reference_status"] == "limited"
    ]
    assert limited and all(case["history"] and not case["evidence"] for case in limited)
    empty = [case for case in cases if not case["evidence"]]
    assert any(case["reference"]["expected_model_calls"] == 1 for case in empty)
    zero_call = [
        case for case in empty if case["reference"]["expected_model_calls"] == 0
    ]
    assert zero_call
    for case in zero_call:
        assert (
            not case["history"]
            and case["reference"]["expected_reference_status"] is None
        )
        assert case["reference"]["status"] == "insufficient_evidence"


def test_new_questions_are_not_copies_of_old_development_questions(
    cases: list[dict[str, Any]],
) -> None:
    old = json.loads(
        DATA.with_name("answer-strategy-development.json").read_text(encoding="utf-8")
    )
    assert not (
        {case["question"] for case in cases} & {case["question"] for case in old}
    )
    # 精确去重不证明语义模板独立；近重复、主题复用仍需人工/AI逐题审阅。
