"""对象澄清必须保留任务，短答只能选择已提供的候选。"""

import pytest

from zhiju.chat.clarification import Clarification, QuestionContext, resolve_selection
from zhiju.chat.service import AnswerParser, AnswerProtocolError


def pending() -> QuestionContext:
    return QuestionContext(
        question="Kissables 与 Kisses，我想问它的包装材料。",
        attribute="包装材料",
        options=["Hershey Kissables", "Hershey's Kisses"],
    )


@pytest.mark.parametrize(
    "reply", ["2", "第二个", "后者", "Kisses", "我选 Hershey's Kisses"]
)
def test_short_selection_keeps_original_task(reply: str) -> None:
    resolved = resolve_selection(reply, pending())
    assert resolved is not None and resolved.selected == "Hershey's Kisses"
    assert resolved.question == pending().question
    assert "包装材料" in resolved.query()


def test_invalid_selection_reasks_but_new_topic_drops_pending() -> None:
    assert resolve_selection("3", pending()) == pending()
    assert resolve_selection("都不是", pending()) is None
    assert resolve_selection("换个话题，SDK超时是多少？", pending()) is None
    assert resolve_selection("SDK超时是多少？", pending()) is None


def test_choices_must_be_distinct_and_grounded() -> None:
    with pytest.raises(ValueError):
        Clarification(attribute="包装", options=["A", "a"])
    value = Clarification(attribute="包装", options=["A", "B"])
    value.validate_sources(["A wraps X.", "B wraps Y."])
    with pytest.raises(ValueError):
        value.validate_sources(["A only"])


@pytest.mark.parametrize(
    "reply",
    ["解释SDK配置", "SDK超时是多少", "请介绍重试机制", "Explain SDK configuration"],
)
def test_new_question_without_punctuation_ends_pending_choice(reply: str) -> None:
    assert resolve_selection(reply, pending()) is None


def test_long_question_keeps_constraints_without_overflowing_retrieval() -> None:
    context = pending().model_copy(
        update={"question": "x" * 4096, "selected": "Hershey's Kisses"}
    )
    assert len(context.query()) <= 4096
    assert context.query() == context.question
    assert context.selected == "Hershey's Kisses"


def test_structured_clarification_header_is_not_exposed_as_body() -> None:
    parser = AnswerParser()
    output = '{"status":"needs_clarification","clarification":{"attribute":"包装材料","options":["A","B"]}}\n请选对象。'
    body = "".join(parser.feed(ch) for ch in output)
    assert body == "请选对象。"
    assert parser.clarification == Clarification(
        attribute="包装材料", options=["A", "B"]
    )
    with pytest.raises(AnswerProtocolError):
        AnswerParser().feed(output.replace("needs_clarification", "answered"))
