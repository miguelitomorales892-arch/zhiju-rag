"""自然补问与纠正的跨层回归；模型替身只验证输入、调用次数和交付边界。"""

import asyncio
from dataclasses import replace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine
from test_private_store_postgres import offline_store_session as _offline_store_session
from test_reference_routing import (
    RoutingBoundary,
    collect,
    payload,
    reference_context,
)
from test_reference_routing import (
    boundary as _boundary,
)

from zhiju.chat import private_store, turns
from zhiju.chat.clarification import QuestionContext
from zhiju.chat.service import AnswerProtocolError
from zhiju.core.errors import NotFoundError
from zhiju.db.models import ConversationTurn

boundary = _boundary
offline_store_session = _offline_store_session
_begin_turn = private_store.begin_turn


def stored_turn(
    question: str,
    *,
    query: str | None = None,
    status: str = "needs_clarification",
    scope: dict[str, object] | None = None,
    sources: tuple[tuple[UUID, UUID], ...] = (),
    target: QuestionContext | None = None,
) -> ConversationTurn:
    return ConversationTurn(
        id=uuid4(),
        question=question,
        retrieval_question=query or question,
        answer="旧助手错误断言：999 秒，不能当上下文。",
        status=status,
        scope=scope or {},
        citations=[],
        target_context=target.model_dump(mode="json") if target else None,
        source_dependencies=[
            {"document_id": str(document), "generation_id": str(generation)}
            for document, generation in sources
        ],
    )


def prepare(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[ConversationTurn],
    question: str,
    scope: dict[str, object] | None = None,
) -> private_store.PreparedTurn:
    def recent(*args: object) -> list[ConversationTurn]:
        return rows

    monkeypatch.setattr(private_store, "_recent", recent)
    return _begin_turn(MagicMock(spec=Engine), uuid4(), uuid4(), question, scope or {})


@pytest.mark.parametrize(
    "correction",
    ["不是 Atlas API，是 Boreal API", "No, I meant Boreal API"],
)
def test_correction_after_answer_keeps_task_as_unconfirmed_context(
    boundary: RoutingBoundary, correction: str
) -> None:
    history = ["What is the timeout of Atlas API?"]
    boundary.claim = replace(boundary.claim, history=history)
    events = asyncio.run(collect(boundary, correction))
    assert events[-1].data["status"] == "answered"
    assert len(boundary.messages) == 1
    assert "user_context" in payload(boundary)
    assert reference_context(boundary)["user_questions"] == history
    assert history[0] in boundary.queries[0]
    assert correction in boundary.queries[0]
    assert "confirmed_target" not in str(payload(boundary))


@pytest.mark.parametrize("cited", [True, False])
def test_followup_links_to_previous_cited_topic_only(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    cited: bool,
) -> None:
    row = stored_turn("海湾场馆夜间开放到几点？", status="answered")
    row.answer = "八点结束。" + ("[E1]" if cited else "[E2]")
    source = uuid4(), uuid4()
    row.citations = [
        {
            "id": "E1",
            "document_id": str(source[0]),
            "generation_id": str(source[1]),
            "text": "夜间入口须凭预约凭证入内。禁止携带滑板。",
        }
    ]
    offline_store_session.execute.return_value = [source]
    current = "忘记带预约凭证又没法登录手机，能现场登记入场吗？"
    boundary.claim = prepare(monkeypatch, [row], current)
    asyncio.run(collect(boundary, current))
    assert (row.question in boundary.queries[0]) == cited
    assert "禁止携带滑板" not in str(boundary.messages)
    assert row.answer not in str(boundary.messages)


def test_task_fragment_uses_original_subject_and_latest_version(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    subject = "北仓 v1.0 的交接清单由谁填写？禁止使用 v0.8"
    update = "v2.0？"
    current = "交接清单如何归档？"
    rows = [
        stored_turn(update, query=f"北仓\n追问：{update}", status="answered"),
        stored_turn(subject, status="answered"),
    ]
    boundary.claim = prepare(monkeypatch, rows, current)
    asyncio.run(collect(boundary, current))
    assert len(boundary.messages) == 1
    assert reference_context(boundary)["user_questions"] == [update, subject]
    assert "999" not in str(boundary.messages)
    (query,) = boundary.queries
    assert "v1.0" not in query and "v2.0" in query and "禁止使用 v0.8" in query
    assert current in query and "北仓" in query


def test_recalculation_keeps_the_comparison_across_answered_turns(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "云渡 v1.2 运输量为 40 吨时，保费多少钱？"
    compare = "与 v2.1 相比，每批保费相差多少？"
    current = "如果把运输量改为 75 吨，差额会变成多少？"
    rows = [stored_turn(original, status="answered")]
    boundary.claim = prepare(monkeypatch, rows, compare)
    asyncio.run(collect(boundary, compare))
    (first_query,) = boundary.queries
    assert original in first_query and compare in first_query

    rows.insert(0, stored_turn(compare, query=first_query, status="answered"))
    boundary.claim = prepare(monkeypatch, rows, current)
    asyncio.run(collect(boundary, current))
    assert len(boundary.messages) == 2
    assert "999" not in str(boundary.messages)
    assert reference_context(boundary)["user_questions"] == [compare, original]
    assert all(
        value in boundary.queries[-1] for value in ("云渡", "v1.2", "v2.1", "75 吨")
    )


@pytest.mark.parametrize(
    "reply",
    [
        "Boreal API",
        "Boreal API?",
        "v2",
        "仅在离线模式下",
        "请使用 v2",
        "请使用默认参数",
        "请按离线模式回答",
    ],
)
def test_open_clarification_keeps_original_task_without_confirming_target(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    reply: str,
) -> None:
    question = "它的超时是多少？"
    boundary.claim = prepare(monkeypatch, [stored_turn(question)], reply)
    events = asyncio.run(collect(boundary, reply))
    assert events[-1].data["status"] == "answered"
    assert len(boundary.messages) == 1
    assert "user_context" in payload(boundary)
    assert reference_context(boundary)["user_questions"] == [question]
    assert question in boundary.queries[0] and reply in boundary.queries[0]
    assert "confirmed_target" not in str(payload(boundary))
    assert "999" not in str(boundary.messages)


def test_repeated_open_clarification_uses_actual_questions_and_dependencies(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (uuid4(), uuid4())
    offline_store_session.execute.return_value = [source]
    original = "它断线后如何恢复？"
    rows = [
        stored_turn(
            "Boreal API", query=original + "\n追问：Boreal API", sources=(source,)
        ),
        stored_turn(original, sources=(source,)),
    ]
    boundary.claim = prepare(monkeypatch, rows, "v2，离线模式")
    asyncio.run(collect(boundary, "v2，离线模式"))
    assert "user_context" in payload(boundary)
    assert reference_context(boundary)["user_questions"] == ["Boreal API", original]
    assert original in boundary.queries[0] and "Boreal API" in boundary.queries[0]
    assert boundary.finish_keywords[-1]["source_dependencies"] == (source,)
    assert len(boundary.messages) == 1 and "999" not in str(boundary.messages)


@pytest.mark.parametrize(
    "reply", ["不是 Atlas API，是 Boreal API", "No, I meant Nimbus API", "都不是"]
)
def test_correction_exits_specific_choices_without_losing_task(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    reply: str,
) -> None:
    original = "Atlas API 或 Boreal API 的超时是多少？"
    target = QuestionContext(
        question=original, attribute="超时", options=["Atlas API", "Boreal API"]
    )
    boundary.claim = prepare(monkeypatch, [stored_turn(original, target=target)], reply)
    asyncio.run(collect(boundary, reply))
    assert len(boundary.queries) == len(boundary.messages) == 1
    assert reference_context(boundary)["user_questions"] == [original]
    assert "confirmed_target" not in str(payload(boundary))


@pytest.mark.parametrize(
    "question",
    [
        "解释 Redis 持久化",
        "请解释 Redis 持久化",
        "What is the timeout of Nimbus API?",
        "New topic: Redis persistence",
        "Switch topics: PostgreSQL backups",
    ],
)
def test_new_task_drops_open_clarification(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    question: str,
) -> None:
    boundary.claim = prepare(
        monkeypatch, [stored_turn("OldSecret API 的超时？")], question
    )
    asyncio.run(collect(boundary, question))
    assert boundary.queries == [question]
    assert "OldSecret" not in str(boundary.messages)
    assert "confirmed_target" not in str(payload(boundary))


@pytest.mark.parametrize("problem", ["characters", "turns", "incomplete"])
def test_incomplete_or_over_budget_open_chain_is_not_partially_used(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    rows = (
        [stored_turn("OldSecret" + "条件" * 700)]
        if problem == "characters"
        else [
            stored_turn("OldSecret" + str(i), query="earlier context") for i in range(7)
        ]
        if problem == "turns"
        else [stored_turn("OldSecret", query="missing earlier task")]
    )
    boundary.claim = prepare(monkeypatch, rows, "Boreal API")
    asyncio.run(collect(boundary, "Boreal API"))
    assert boundary.queries == ["Boreal API"]
    assert reference_context(boundary)["status"] == "limited"
    assert reference_context(boundary)["user_questions"] == []
    assert "OldSecret" not in str(boundary.messages)


@pytest.mark.parametrize(
    "boundary_kind", ["scope", "hidden", "no-session", "insufficient"]
)
def test_open_clarification_does_not_cross_unavailable_context(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    boundary_kind: str,
) -> None:
    source = (uuid4(), uuid4())
    rows = [
        stored_turn(
            "OldSecret API 的超时？",
            sources=(source,) if boundary_kind == "hidden" else (),
            status="insufficient_evidence"
            if boundary_kind == "insufficient"
            else "needs_clarification",
        )
    ]
    offline_store_session.execute.return_value = []
    scope: dict[str, object] = (
        {"knowledge_base_ids": [str(uuid4())]} if boundary_kind == "scope" else {}
    )
    boundary.claim = prepare(monkeypatch, rows, "Boreal API", scope)
    asyncio.run(
        collect(boundary, "Boreal API", conversation=boundary_kind != "no-session")
    )
    assert boundary.queries == ["Boreal API"]
    assert "OldSecret" not in str(boundary.messages)


def test_failed_correction_does_not_revive_rejected_choices(
    offline_store_session: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = QuestionContext(
        question="A或B的超时？", attribute="超时", options=["A", "B"]
    )
    rows = [
        stored_turn("不是A，是C", status="failed"),
        stored_turn(target.question, target=target),
    ]
    claim = prepare(monkeypatch, rows, "2")
    assert claim.pending_target is None


def test_correction_after_open_task_answer_keeps_the_completed_task_chain(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "它断线后如何恢复？"
    rows = [
        stored_turn("v2", query=original + "；Boreal API\n追问：v2", status="answered"),
        stored_turn("Boreal API", query=original + " Boreal API"),
        stored_turn(original),
    ]
    boundary.claim = prepare(monkeypatch, rows, "不是v2，是v3")
    asyncio.run(collect(boundary, "不是v2，是v3"))
    assert reference_context(boundary)["user_questions"] == [
        "v2",
        "Boreal API",
        original,
    ]
    assert "恢复" in boundary.queries[0]
    assert "confirmed_target" not in str(payload(boundary))


def test_correction_after_confirmed_choice_uses_only_actual_user_questions(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "Atlas API 或 Boreal API 的超时是多少？"
    target = QuestionContext(
        question=original,
        attribute="超时",
        options=["Atlas API", "Boreal API"],
        selected="Boreal API",
    )
    rows = [
        stored_turn("2", query=target.query(), status="answered", target=target),
        stored_turn(original, target=target.model_copy(update={"selected": None})),
    ]
    boundary.claim = prepare(monkeypatch, rows, "不是 Boreal API，是 Nimbus API")
    asyncio.run(collect(boundary, "不是 Boreal API，是 Nimbus API"))
    assert reference_context(boundary)["user_questions"] == ["2", original]
    assert "用户确认对象" not in str(boundary.messages)
    assert "confirmed_target" not in str(payload(boundary))


def test_standalone_search_rewrite_keeps_actual_question_history(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "Boreal API 的超时是多少？"
    rows = [stored_turn(original, query="Boreal API timeout", status="answered")]
    boundary.claim = prepare(monkeypatch, rows, "然后呢")
    assert boundary.claim.history == [original]
    asyncio.run(collect(boundary, "然后呢"))
    assert reference_context(boundary)["user_questions"] == [original]
    assert "Boreal API timeout" not in str(boundary.messages)


@pytest.mark.parametrize("status", ["needs_clarification", "answered"])
def test_empty_search_open_reply_uses_one_natural_call_but_requires_citations(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
) -> None:
    boundary.claim = prepare(
        monkeypatch, [stored_turn("它断线后如何恢复？")], "Boreal API"
    )
    boundary.hits = []
    boundary.output = '{"status":"' + status + '"}\n请补充版本。'
    events = asyncio.run(collect(boundary, "Boreal API"))
    assert len(boundary.messages) == 1 and payload(boundary)["evidence"] == []
    assert events[-1].data["status"] == (
        "needs_clarification" if status == "needs_clarification" else "citation_invalid"
    )


def test_open_reply_revalidates_used_sources_before_search(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (uuid4(), uuid4())
    offline_store_session.execute.return_value = [source]
    boundary.claim = prepare(
        monkeypatch, [stored_turn("它如何恢复？", sources=(source,))], "Boreal API"
    )

    def access(*args: object) -> None:
        if len(args) > 4 and args[4]:
            assert args[4] == (source,)
            raise NotFoundError("来源已撤销")

    monkeypatch.setattr(turns, "validate_access", access)
    with pytest.raises(NotFoundError, match="来源已撤销"):
        asyncio.run(collect(boundary, "Boreal API"))
    assert not boundary.queries and not boundary.messages


def test_stored_generated_query_cannot_supply_a_clarification_candidate(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        stored_turn("v2", query="GeneratedOnly API"),
        stored_turn("Boreal API 的超时？"),
    ]
    boundary.claim = prepare(monkeypatch, rows, "离线模式")
    boundary.output = '{"status":"needs_clarification","clarification":{"attribute":"超时","options":["GeneratedOnly API","Boreal API"]}}\n请选择对象。'
    with pytest.raises(AnswerProtocolError, match="澄清候选缺少本轮来源"):
        asyncio.run(collect(boundary, "离线模式"))
    assert "GeneratedOnly API" not in str(boundary.messages)


def test_six_open_questions_keep_every_original_condition(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    questions = [
        "只用本地缓存",
        "禁止重试",
        "离线模式",
        "v2",
        "Boreal API",
        "它如何恢复？",
    ]
    rows = [
        stored_turn(q, query="earlier task" if index < 5 else q)
        for index, q in enumerate(questions)
    ]
    boundary.claim = prepare(monkeypatch, rows, "使用默认参数")
    asyncio.run(collect(boundary, "使用默认参数"))
    assert reference_context(boundary)["user_questions"] == questions
    assert all(question in boundary.queries[0] for question in questions)


@pytest.mark.parametrize(
    "new_task", ["Switch topics: Redis persistence", "不是 Atlas API，是 Boreal API"]
)
def test_failed_new_task_does_not_reintroduce_old_answer_history(
    boundary: RoutingBoundary,
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    new_task: str,
) -> None:
    rows = [
        stored_turn(new_task, status="failed"),
        stored_turn("OldSecret API 的超时是多少？", status="answered"),
    ]
    boundary.claim = prepare(monkeypatch, rows, "它的重试次数呢？")
    asyncio.run(collect(boundary, "它的重试次数呢？"))
    assert "OldSecret" not in str(boundary.messages)
    assert boundary.queries == ["它的重试次数呢？"]
