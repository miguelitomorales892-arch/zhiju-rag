"""结构回归只证明护栏，不以模型替身宣称真实关系理解通过。"""

import asyncio
import json
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self

import pytest
from langchain_core.messages import BaseMessage
from test_chat_service import hit

from zhiju.chat import target_guard
from zhiju.chat.citations import make_citations
from zhiju.chat.target_guard import TargetPlan, validate_result
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded
from zhiju.model_gateway.chat import ChatModelDelta, ChatModelError
from zhiju.settings import Settings


def test_question_structure_derives_relation_without_naming_unknown_target() -> None:
    raw = '{"subject":"Hershey Kissables","object":null,"relation":"shaped like","asked_attribute":"material of wrapping"}'
    question = "What kind of material forms the wrapping for the chocolate candies that Hershey Kissables were shaped like?"
    plan = target_guard.QuestionStructure.model_validate_json(raw).to_plan(question)
    assert plan.kind == "relation" and plan.anchor == "Hershey Kissables"
    assert plan.anchor_role == "subject" and plan.relation == "shaped like"


@pytest.mark.parametrize(
    ("question", "subject", "obj", "anchor", "role"),
    [
        (
            "What material wraps the candies that are shaped like Vela candies?",
            None,
            "Vela candies",
            "Vela candies",
            "object",
        ),
        (
            "What material wraps the candies that Nera candies are shaped like?",
            "Nera candies",
            None,
            "Nera candies",
            "subject",
        ),
        (
            "What color are the models that are shaped like Orion vessels?",
            None,
            "Orion vessels",
            "Orion vessels",
            "object",
        ),
    ],
)
def test_relation_slots_derive_direction_without_a_model_role_label(
    question: str,
    subject: str | None,
    obj: str | None,
    anchor: str,
    role: str,
) -> None:
    plan = target_guard.QuestionStructure(
        subject=subject,
        object=obj,
        relation="are shaped like",
        asked_attribute="material" if "material" in question else "color",
    ).to_plan(question)
    assert (
        plan.kind == "relation" and plan.anchor == anchor and plan.anchor_role == role
    )


@pytest.mark.parametrize(
    "slots",
    [
        {"subject": None, "object": None},
        {"subject": "Nera candies", "object": "Vela candies"},
        {"subject": "Vela candies", "object": None},
        {"subject": None, "object": "Vela candies", "direct_entity": "Vela candies"},
    ],
)
def test_relation_slots_require_one_unknown_end_and_question_order(
    slots: dict[str, str | None],
) -> None:
    with pytest.raises(ValueError):
        target_guard.QuestionStructure.model_validate(
            {
                **slots,
                "relation": "are shaped like",
                "asked_attribute": "wrapping material",
            }
        ).to_plan("What material wraps the candies that are shaped like Vela candies?")


def test_repeated_anchor_cannot_supply_a_convenient_relation_direction() -> None:
    with pytest.raises(ValueError):
        target_guard.QuestionStructure(
            subject="Vela",
            object=None,
            relation="resembles",
            asked_attribute="color",
        ).to_plan("What color is Vela's toy that resembles Vela?")


@pytest.mark.parametrize("raw", ['{"kind":"unsupported","anchor_role":""}', "{}"])
def test_empty_unsupported_cannot_bypass_question_parsing(raw: str) -> None:
    with pytest.raises(ValueError):
        target_guard.QuestionStructure.model_validate_json(raw).to_plan("What wraps X?")


def test_only_separate_grounded_questions_can_use_complex_fallback() -> None:
    question = "Who wrote Northwind, and what nationality is that author?"
    plan = target_guard.QuestionStructure(
        subquestions=["Who wrote Northwind", "what nationality is that author?"]
    ).to_plan(question)
    assert plan.kind == "unsupported"
    for parts in (
        ["Who wrote Northwind"],
        ["Who wrote Northwind", "Who wrote Northwind"],
        ["Who wrote Northwind", "what material wraps it?"],
    ):
        with pytest.raises(ValueError):
            target_guard.QuestionStructure(subquestions=parts).to_plan(question)
    with pytest.raises(ValueError):
        target_guard.QuestionStructure(
            subquestions=[
                "What material wraps the candies",
                "Nera candies are shaped like?",
            ]
        ).to_plan("What material wraps the candies that Nera candies are shaped like?")


def test_question_structure_preserves_direct_and_genuine_clarification() -> None:
    direct = target_guard.QuestionStructure(
        direct_entity="X", asked_attribute="wrapping material"
    ).to_plan("What is X's wrapping material?")
    assert direct.kind == "direct" and direct.anchor == "X"
    ambiguous = target_guard.QuestionStructure.model_validate(
        {"clarification": {"attribute": "包装", "options": ["A", "B"]}}
    )
    assert ambiguous.to_plan("A还是B的包装？").kind == "clarify"
    with pytest.raises(ValueError):
        ambiguous.to_plan("C的包装？")


@pytest.mark.parametrize(
    ("question", "parts"),
    [
        (
            "What color is the candy which Nera resembles?",
            ["What color is the candy", "which Nera resembles?"],
        ),
        ("What color is the candy which Nera resembles?", ["What", "which"]),
        ("X是什么，Y是什么？", ["是什么", "是什么"]),
    ],
)
def test_relative_clauses_and_question_word_fragments_do_not_enable_fallback(
    question: str, parts: list[str]
) -> None:
    with pytest.raises(ValueError):
        target_guard.QuestionStructure(subquestions=parts).to_plan(question)


def proof() -> dict[str, object]:
    return {
        "status": "answered",
        "target": "Vela candies",
        "bridge": {
            "subject": "Nera candies",
            "relation": "shaped like",
            "object": "Vela candies",
            "evidence_id": "E1",
            "quote": "Nera candies are shaped like Vela candies.",
        },
        "attribute": {
            "owner": "Vela candies",
            "value": "copper foil",
            "evidence_id": "E2",
            "quote": "Vela candies are wrapped in copper foil.",
        },
    }


def test_empty_relation_extraction_is_not_evidence_of_absence() -> None:
    # v3 R01的真实响应形状；证据中同时存在关系与所问属性。
    raw = (
        '{"status":"insufficient_evidence","target":"","bridge":null,"attribute":null}'
    )
    plan = TargetPlan(
        kind="relation",
        anchor="Hershey Kissables",
        relation="were shaped like",
        anchor_role="subject",
        attribute="wrapping material",
    )
    citations = make_citations(
        [
            hit("Hershey Kissables were shaped like miniature Hershey's Kisses."),
            hit(
                "Hershey's Kisses chocolates are wrapped in squares of lightweight aluminum foil."
            ),
        ]
    )
    with pytest.raises(ChatModelError) as error:
        validate_result(raw, plan, citations)
    assert error.value.code == "target_extraction_failed"


def test_unused_direction_is_empty_but_relation_still_requires_direction() -> None:
    raw = '{"kind":"unsupported","anchor":"","relation":"","anchor_role":"","attribute":"","clarification":null}'
    plan = TargetPlan.model_validate_json(raw)
    plan.validate_question("What wraps the candy that A is shaped like?")
    assert plan.kind == "unsupported"
    invalid = plan.model_copy(
        update={
            "kind": "relation",
            "anchor": "A",
            "relation": "shaped like",
            "attribute": "wrapping",
        }
    )
    with pytest.raises(ValueError):
        invalid.validate_question("What wraps the candy that A is shaped like?")


def test_relation_direction_and_attribute_owner_determine_rendered_answer() -> None:
    citations = make_citations(
        [
            hit(
                "Nera candies are shaped like Vela candies. Nera candies are wrapped in paper."
            ),
            hit("Vela candies are wrapped in copper foil."),
        ]
    )
    plan = TargetPlan(
        kind="relation",
        anchor="Nera candies",
        relation="shaped like",
        anchor_role="subject",
        attribute="wrapping material",
    )
    result = validate_result(json.dumps(proof()), plan, citations)
    assert result.status == "answered" and "copper foil" in result.answer
    assert "paper" not in result.answer
    bad = proof()
    bad["target"] = "Nera candies"
    with pytest.raises(ValueError):
        validate_result(json.dumps(bad), plan, citations)
    bad = proof()
    bad["attribute"] = {
        "owner": "Nera candies",
        "value": "paper",
        "evidence_id": "E1",
        "quote": "Nera candies are wrapped in paper.",
    }
    with pytest.raises(ValueError):
        validate_result(json.dumps(bad), plan, citations)


def test_missing_target_property_does_not_use_neighbor_property() -> None:
    citations = make_citations(
        [hit("Kissables are shaped like Kisses and have a sugar shell.")]
    )
    plan = TargetPlan(
        kind="relation",
        anchor="Kissables",
        relation="shaped like",
        anchor_role="subject",
        attribute="包装材料",
    )
    value = {
        "status": "insufficient_evidence",
        "target": "Kisses",
        "bridge": {
            "subject": "Kissables",
            "relation": "shaped like",
            "object": "Kisses",
            "evidence_id": "E1",
            "quote": "Kissables are shaped like Kisses and have a sugar shell.",
        },
        "attribute": None,
    }
    answer = validate_result(json.dumps(value), plan, citations)
    assert answer.status == "insufficient_evidence" and "Kisses" in answer.answer
    assert "本次未提取到" in answer.answer and "不能确认" in answer.answer
    assert "当前证据未提供" not in answer.answer
    assert "sugar" not in answer.answer
    value.update(
        status="answered",
        attribute={
            "owner": "Kisses",
            "value": "sugar shell",
            "evidence_id": "E1",
            "quote": citations[0].text,
        },
    )
    with pytest.raises(ValueError):
        validate_result(json.dumps(value), plan, citations)


def test_inverse_relation_and_invented_quote() -> None:
    citations = make_citations(
        [
            hit("Nera candies are shaped like Vela candies."),
            hit("Nera candies are wrapped in paper."),
        ]
    )
    plan = TargetPlan(
        kind="relation",
        anchor="Vela candies",
        relation="shaped like",
        anchor_role="object",
        attribute="wrapping material",
    )
    value = proof()
    value.update(
        target="Nera candies",
        attribute={
            "owner": "Nera candies",
            "value": "paper",
            "evidence_id": "E2",
            "quote": citations[1].text,
        },
    )
    assert "paper" in validate_result(json.dumps(value), plan, citations).answer
    value["attribute"] = {
        "owner": "Nera candies",
        "value": "gold",
        "evidence_id": "E2",
        "quote": "Nera candies are wrapped in gold.",
    }
    with pytest.raises(ValueError):
        validate_result(json.dumps(value), plan, citations)


def test_negated_bridge_cannot_establish_a_positive_relation() -> None:
    citations = make_citations(
        [
            hit("Nera candies are not shaped like Vela candies."),
            hit("Vela candies are wrapped in copper foil."),
        ]
    )
    plan = TargetPlan(
        kind="relation",
        anchor="Nera candies",
        relation="shaped like",
        anchor_role="subject",
        attribute="wrapping material",
    )
    value = proof()
    value["bridge"] = {
        "subject": "Nera candies",
        "relation": "shaped like",
        "object": "Vela candies",
        "evidence_id": "E1",
        "quote": citations[0].text,
    }
    with pytest.raises(ValueError):
        validate_result(json.dumps(value), plan, citations)


def test_attribute_owner_cannot_match_prefix_of_another_entity() -> None:
    plan = TargetPlan(kind="direct", anchor="B", attribute="wrapping material")
    value = {
        "status": "answered",
        "target": "B",
        "bridge": None,
        "attribute": {
            "owner": "B",
            "value": "foil",
            "evidence_id": "E1",
            "quote": "Bobby uses foil.",
        },
    }
    with pytest.raises(ValueError):
        validate_result(
            json.dumps(value), plan, make_citations([hit("Bobby uses foil.")])
        )


def test_complete_owner_sentence_can_keep_a_leading_comparison() -> None:
    quote = "Comparable to M&M's, Hershey Kissables were shaped like miniature Hershey's Kisses and were coated in a thick sugar shell."
    plan = TargetPlan(kind="direct", anchor="Hershey Kissables", attribute="coating")
    value = {
        "status": "answered",
        "target": "Hershey Kissables",
        "bridge": None,
        "attribute": {
            "owner": "Hershey Kissables",
            "value": "thick sugar shell",
            "evidence_id": "E1",
            "quote": quote,
        },
    }
    answer = validate_result(json.dumps(value), plan, make_citations([hit(quote)]))
    assert answer.status == "answered" and "Comparable to M&M's" in answer.answer


def test_selected_target_cannot_take_comparison_subjects_property() -> None:
    quote = "Kissables are shaped like Kisses and have a sugar shell."
    plan = TargetPlan(kind="direct", anchor="Kisses", attribute="wrapping material")
    value = {
        "status": "answered",
        "target": "Kisses",
        "bridge": None,
        "attribute": {
            "owner": "Kisses",
            "value": "sugar shell",
            "evidence_id": "E1",
            "quote": quote,
        },
    }
    with pytest.raises(ValueError):
        validate_result(json.dumps(value), plan, make_citations([hit(quote)]))


def test_bridge_fragment_is_completed_from_its_unique_source_line() -> None:
    source = "Comparable to other sweets, Nera candies are shaped like miniature Vela candies and use paper."
    value = proof()
    bridge = value["bridge"]
    assert isinstance(bridge, dict)
    bridge["quote"] = "Nera candies are shaped like miniature Vela candies"
    plan = TargetPlan(
        kind="relation",
        anchor="Nera candies",
        relation="shaped like",
        attribute="wrapping material",
    )
    result = validate_result(
        json.dumps(value),
        plan,
        make_citations([hit(source), hit("Vela candies are wrapped in copper foil.")]),
    )
    assert result.status == "answered" and "copper foil" in result.answer


@pytest.mark.parametrize(
    "source",
    [
        "If approved, Nera candies are shaped like Vela candies.",
        "Nera candies are shaped like Vela candies.\nIf approved, Nera candies are shaped like Vela candies.",
    ],
)
def test_bridge_completion_never_drops_conditions_or_chooses_between_lines(
    source: str,
) -> None:
    value = proof()
    bridge = value["bridge"]
    assert isinstance(bridge, dict)
    bridge["quote"] = "Nera candies are shaped like Vela candies"
    plan = TargetPlan(
        kind="relation",
        anchor="Nera candies",
        relation="shaped like",
        attribute="wrapping material",
    )
    with pytest.raises(ValueError):
        validate_result(
            json.dumps(value),
            plan,
            make_citations(
                [hit(source), hit("Vela candies are wrapped in copper foil.")]
            ),
        )


def test_relation_endpoint_cannot_match_prefix_of_another_entity() -> None:
    value = proof()
    bridge = value["bridge"]
    assert isinstance(bridge, dict)
    bridge["quote"] = "Nera candies are shaped like Vela candiesExtra."
    plan = TargetPlan(
        kind="relation",
        anchor="Nera candies",
        relation="shaped like",
        attribute="wrapping material",
    )
    with pytest.raises(ValueError):
        validate_result(
            json.dumps(value),
            plan,
            make_citations(
                [
                    hit(str(bridge["quote"])),
                    hit("Vela candies are wrapped in copper foil."),
                ]
            ),
        )


@pytest.mark.parametrize(
    "mode",
    [
        "normal",
        "wrong_owner",
        "budget",
        "cancel",
        "selected_long",
        "translated",
        "old_unsupported",
        "inverse",
        "empty_bridge",
        "empty_plan",
    ],
)
def test_pipeline_separates_question_from_evidence_and_never_retries(
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    calls: list[dict[str, object]] = []
    reserved: list[str] = []
    closed: list[bool] = []
    entered = asyncio.Event()
    question = (
        "x" * 4096
        if mode == "selected_long"
        else "What wraps candies that Nera candies are shaped like?"
    )
    plan = TargetPlan(
        kind="relation",
        anchor="Nera candies",
        relation="shaped like",
        anchor_role="subject",
        attribute="wrapping material",
    )
    if mode == "translated":
        plan.relation = "模仿"
        question = "Nera candies 模仿的糖果用什么包装？"
    elif mode == "inverse":
        plan.anchor = "Vela candies"
        plan.anchor_role = "object"
        question = "What material wraps the candies that are shaped like Vela candies?"

    class Model:
        def __init__(self, settings: Settings) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            kind: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            closed.append(True)

        async def stream(
            self, messages: list[BaseMessage]
        ) -> AsyncIterator[ChatModelDelta]:
            data = json.loads(str(messages[-1].content))
            calls.append(data)
            if mode == "cancel":
                entered.set()
                await asyncio.Event().wait()
            if len(calls) == 1 and mode != "selected_long":
                assert set(data) == {"question"}
                yield ChatModelDelta(
                    '{"kind":"unsupported","anchor_role":""}'
                    if mode == "old_unsupported"
                    else "{}"
                    if mode == "empty_plan"
                    else target_guard.QuestionStructure(
                        subject=plan.anchor if plan.anchor_role == "subject" else None,
                        object=plan.anchor if plan.anchor_role == "object" else None,
                        relation=plan.relation,
                        asked_attribute=plan.attribute,
                    ).model_dump_json(),
                    {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                )
            else:
                value = proof()
                if mode == "selected_long":
                    value["bridge"] = None
                    assert data["question"] == "x" * 4096
                    assert data["plan"]["anchor"] == "Vela candies"
                if mode == "wrong_owner":
                    value["target"] = "Nera candies"
                elif mode == "empty_bridge":
                    value.update(
                        status="insufficient_evidence",
                        target="",
                        bridge=None,
                        attribute=None,
                    )
                elif mode == "inverse":
                    assert data["plan"]["anchor_role"] == "object"
                    value.update(
                        target="Nera candies",
                        attribute={
                            "owner": "Nera candies",
                            "value": "paper",
                            "evidence_id": "E2",
                            "quote": "Nera candies are wrapped in paper.",
                        },
                    )
                yield ChatModelDelta(
                    json.dumps(value),
                    {"input_tokens": 20, "output_tokens": 5, "total_tokens": 25},
                )

    monkeypatch.setattr(target_guard, "ChatModelClient", Model)

    async def authorize(component: str, amount: int) -> None:
        assert amount > 0
        reserved.append(component)
        if mode == "budget":
            raise DeepBudgetExceeded("request_budget")

    async def run() -> None:
        coroutine = target_guard.answer_with_target(
            Settings(_env_file=None),
            question,
            make_citations(
                [
                    hit("Nera candies are shaped like Vela candies."),
                    hit(
                        "Nera candies are wrapped in paper."
                        if mode == "inverse"
                        else "Vela candies are wrapped in copper foil."
                    ),
                ]
            ),
            authorize,
            selected_target="Vela candies" if mode == "selected_long" else None,
            attribute="wrapping material" if mode == "selected_long" else None,
        )
        if mode == "budget":
            with pytest.raises(DeepBudgetExceeded):
                await coroutine
            assert calls == []
        elif mode in {"old_unsupported", "empty_plan"}:
            with pytest.raises(ChatModelError) as caught:
                await coroutine
            assert caught.value.code == "target_plan_invalid" and len(calls) == 1
            assert reserved == ["target_plan"]
        elif mode == "empty_bridge":
            with pytest.raises(ChatModelError) as caught:
                await coroutine
            assert caught.value.code == "target_extraction_failed" and len(calls) == 2
            assert reserved == ["target_plan", "target_answer"]
        elif mode == "wrong_owner":
            with pytest.raises(ChatModelError, match="一致性"):
                await coroutine
            assert len(calls) == 2
        elif mode == "cancel":
            task = asyncio.create_task(coroutine)
            await asyncio.wait_for(entered.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert len(calls) == 1 and closed == [True]
        elif mode == "translated":
            result = await coroutine
            assert result.status == "unsupported"
            assert reserved == ["target_plan"] and len(calls) == 1
        elif mode == "selected_long":
            result = await coroutine
            assert result.status == "answered"
            assert reserved == ["target_answer"] and len(calls) == 1
        else:
            result = await coroutine
            assert result.status == "answered"
            if mode == "inverse":
                assert "Nera candies" in result.answer and "paper" in result.answer
            assert result.usage == {
                "input_tokens": 30,
                "output_tokens": 10,
                "total_tokens": 40,
            }
            assert reserved == ["target_plan", "target_answer"]
            assert len(calls) == 2 and len(closed) == 2

    asyncio.run(run())
