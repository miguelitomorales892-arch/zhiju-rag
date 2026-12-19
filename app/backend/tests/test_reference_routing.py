"""指代候选穿过真实编排与回答流程；模型替身只证明路由，不证明语义质量。"""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import dataclass, field, replace
from threading import Event
from types import TracebackType
from typing import Self
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import BaseMessage
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine
from test_chat_service import hit

from zhiju import main
from zhiju.api.dependencies import get_current_user, get_runtime_settings
from zhiju.chat import observation, private_store, service, target_guard, turns
from zhiju.chat.budget import DeepBudget
from zhiju.chat.clarification import QuestionContext, SourceDependency
from zhiju.chat.runtime import ChatRuntime
from zhiju.chat.service import AnswerProtocolError
from zhiju.chat.types import ChatEvent, ChatRequest, Citation
from zhiju.core.errors import ConflictError, NotFoundError
from zhiju.db.models import User
from zhiju.knowledge_base import retrieval
from zhiju.knowledge_base.retrieval_types import SearchHit, SearchResult
from zhiju.model_gateway.chat import ChatModelDelta
from zhiju.settings import Settings


@dataclass
class RoutingBoundary:
    """只记录外部边界；prepare_context、解析、引用与私有编排均使用真实实现。"""

    engine: Engine
    claim: private_store.PreparedTurn = field(
        default_factory=lambda: private_store.PreparedTurn(uuid4(), [], [], False, None)
    )
    hits: list[SearchHit] = field(
        default_factory=lambda: [hit("CacheWarmer 的缓存 TTL 是300秒。")]
    )
    output: str = '{"status":"answered"}\n模拟正文 [E1]。'
    queries: list[str] = field(default_factory=list)
    messages: list[list[BaseMessage]] = field(default_factory=list)
    finished: list[tuple[object, ...]] = field(default_factory=list)
    finish_keywords: list[dict[str, object]] = field(default_factory=list)
    claimed: int = 0


@pytest.fixture
def boundary(monkeypatch: pytest.MonkeyPatch) -> Iterator[RoutingBoundary]:
    probe = RoutingBoundary(create_engine("sqlite://"))

    def begin(*args: object) -> private_store.PreparedTurn:
        probe.claimed += 1
        return probe.claim

    def search(*args: object, **kwargs: object) -> SearchResult:
        query = args[3]
        assert isinstance(query, str)
        probe.queries.append(query)
        return SearchResult(probe.hits, "vector", "reference-routing-test", {})

    def finish(*args: object, **kwargs: object) -> None:
        probe.finished.append(args)
        probe.finish_keywords.append(kwargs)

    def reserve(budget: DeepBudget, component: str, amount: int) -> None:
        # 只替换 PostgreSQL 日账本写入，保留供实际回答事件展示的预留记录。
        budget.reserved[component] = budget.reserved.get(component, 0) + amount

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
            pass

        async def stream(
            self, messages: list[BaseMessage]
        ) -> AsyncIterator[ChatModelDelta]:
            probe.messages.append(messages)
            yield ChatModelDelta(probe.output)

    monkeypatch.setattr(turns, "validate_access", Mock())
    monkeypatch.setattr(service, "validate_access", Mock())
    monkeypatch.setattr(private_store, "begin_turn", begin)
    monkeypatch.setattr(private_store, "validate_turn", Mock())
    monkeypatch.setattr(private_store, "finish_turn", finish)
    monkeypatch.setattr(retrieval, "search_detailed", search)
    monkeypatch.setattr(DeepBudget, "reserve", reserve)
    monkeypatch.setattr(service, "ChatModelClient", Model)
    monkeypatch.setattr(target_guard, "ChatModelClient", Model)
    try:
        yield probe
    finally:
        probe.engine.dispose()


async def collect(
    boundary: RoutingBoundary, question: str, *, conversation: bool = True
) -> list[ChatEvent]:
    return [
        event
        async for event in turns.stream_task(
            boundary.engine,
            Settings(_env_file=None, target_guard_enabled=False),
            uuid4(),
            SecretStr("test-only-token"),
            ChatRequest(
                question,
                [uuid4()],
                conversation_id=uuid4() if conversation else None,
            ),
        )
    ]


def payload(boundary: RoutingBoundary) -> dict[str, object]:
    parsed: object = json.loads(str(boundary.messages[-1][-1].content))
    assert isinstance(parsed, dict)
    return {str(key): value for key, value in parsed.items()}


def reference_context(boundary: RoutingBoundary) -> dict[str, object]:
    context = payload(boundary)["user_context"]
    assert isinstance(context, dict)
    assert "resolved_question" not in context
    reference = context["reference_context"]
    assert isinstance(reference, dict)
    return {str(key): value for key, value in reference.items()}


@pytest.mark.parametrize(
    "conversation", [False, True], ids=["no-session", "empty-session"]
)
@pytest.mark.parametrize(
    "question",
    [
        "调用 SegmentReader 的组件，它自己的缓存 TTL 是多少秒？",
        "The component that calls SegmentReader: what is its cache TTL?",
        "它自己的缓存 TTL 是多少？我指的是 CacheWarmer。",
        "What is its TTL? Here 'it' means CacheWarmer.",
        "Is it possible to configure TLS for APIClient?",
        "那么，CacheWarmer 的缓存 TTL 是多少？",
        "配置字段“它”的类型是什么？",
        "What type is the `it` field in WorkerOptions?",
    ],
    ids=[
        "local-zh",
        "local-en",
        "later-zh",
        "later-en",
        "dummy-it",
        "named-topic",
        "quoted-zh",
        "quoted-en",
    ],
)
def test_reference_signals_reach_one_natural_answer_with_or_without_session(
    boundary: RoutingBoundary, question: str, conversation: bool
) -> None:
    events = asyncio.run(collect(boundary, question, conversation=conversation))
    assert events[-1].data["status"] == "answered"
    assert boundary.queries == [question]
    assert len(boundary.messages) == 1
    assert payload(boundary)["question"] == question
    assert reference_context(boundary) == {
        "status": "missing",
        "user_questions": [],
        "retrieval_query": question,
    }
    assert [event.event for event in events].index("evidence") < [
        event.event for event in events
    ].index("done")


@pytest.mark.parametrize(
    "conversation", [False, True], ids=["no-session", "empty-session"]
)
def test_http_reference_without_evidence_reaches_natural_clarification(
    boundary: RoutingBoundary,
    monkeypatch: pytest.MonkeyPatch,
    conversation: bool,
) -> None:
    """经过实际HTTP路由/运行器/编排/回答，不用替身路由掩盖无会话分支。"""
    boundary.hits = []
    boundary.output = '{"status":"needs_clarification"}\n你指哪个缓存的TTL？'
    settings = Settings(_env_file=None, target_guard_enabled=False)
    monkeypatch.setattr(
        main, "create_database_engine", Mock(return_value=boundary.engine)
    )
    monkeypatch.setattr(observation, "persist_trace", Mock())
    app = main.create_app(settings)

    def current_user() -> User:
        return User(id=uuid4(), username="test", is_active=True, is_admin=False)

    def runtime_settings() -> Settings:
        return settings

    app.dependency_overrides[get_current_user] = current_user
    app.dependency_overrides[get_runtime_settings] = runtime_settings
    question = "请问，它的缓存 TTL 是多少？"
    with TestClient(app) as client:
        response = client.post(
            "/chat/stream",
            headers={"Authorization": "Bearer test-only-token"},
            json={
                "question": question,
                "knowledge_base_ids": [str(uuid4())],
                "conversation_id": str(uuid4()) if conversation else None,
            },
        )
    assert response.status_code == 200
    assert (
        response.text.count("event: done") == 1 and "event: error" not in response.text
    )
    done = json.loads(response.text.rsplit("data: ", 1)[1])
    assert done["status"] == "needs_clarification"
    assert done["answer"] == "你指哪个缓存的TTL？"
    assert boundary.queries == [question] and len(boundary.messages) == 1
    assert reference_context(boundary) == {
        "status": "missing",
        "user_questions": [],
        "retrieval_query": question,
    }
    assert boundary.claimed == int(conversation)


def test_evidence_can_supply_specific_choices_after_reference_retrieval(
    boundary: RoutingBoundary,
) -> None:
    question = "我想核对缓存的过期时间，它的 TTL 是多少？"
    boundary.hits = [
        hit("EmbeddingCache 的 TTL 为24小时；RetrievalCache 的 TTL 为60秒。")
    ]
    boundary.output = (
        '{"status":"needs_clarification","clarification":'
        '{"attribute":"TTL","options":["EmbeddingCache","RetrievalCache"]}}'
        "\n请确认缓存对象。"
    )
    events = asyncio.run(collect(boundary, question))
    done = events[-1].data
    assert boundary.queries == [question] and len(boundary.messages) == 1
    assert done["status"] == "needs_clarification"
    assert "1. EmbeddingCache" in str(done["answer"])
    assert "2. RetrievalCache" in str(done["answer"])
    target = done["target_context"]
    assert isinstance(target, dict)
    assert target["question"] == question and target["attribute"] == "TTL"


@pytest.mark.parametrize(
    "history,question",
    [
        (["AlphaCache 和 BetaCache 各自多久过期？"], "请问，它的 TTL 是多少？"),
        (["Compare AlphaCache and BetaCache."], "Could you tell me its TTL?"),
    ],
    ids=["multiple-zh", "multiple-en"],
)
def test_same_scope_multiple_subjects_are_candidates_not_early_rejection(
    boundary: RoutingBoundary, history: list[str], question: str
) -> None:
    boundary.claim = replace(boundary.claim, history=history)
    # 名称只在安全用户历史中；实际本轮证据没有为某一候选提供TTL答案。
    boundary.hits = [hit("缓存配置需要分别核对对象和版本。")]
    boundary.output = (
        '{"status":"needs_clarification","clarification":'
        '{"attribute":"TTL","options":["AlphaCache","BetaCache"]}}'
        "\n请选择缓存。"
    )
    events = asyncio.run(collect(boundary, question))
    assert events[-1].data["status"] == "needs_clarification"
    assert len(boundary.queries) == 1 and len(boundary.messages) == 1
    assert history[0] in boundary.queries[0] and question in boundary.queries[0]
    assert payload(boundary)["question"] == question
    assert reference_context(boundary) == {
        "status": "candidate",
        "user_questions": history,
        "retrieval_query": boundary.queries[0],
    }
    assert "1. AlphaCache" in str(events[-1].data["answer"])
    assert "2. BetaCache" in str(events[-1].data["answer"])


def test_scope_change_drops_old_history_from_query_and_messages(
    boundary: RoutingBoundary,
) -> None:
    boundary.claim = replace(
        boundary.claim,
        history=["OldSecretCache 和 OldSecretPool 的配置？"],
        scope_changed=True,
    )
    question = "CacheWarmer 的缓存，它的 TTL 是多少？"
    events = asyncio.run(collect(boundary, question))
    assert events[-1].data["status"] == "answered"
    assert boundary.queries == [question] and len(boundary.messages) == 1
    assert "OldSecret" not in str(boundary.messages)
    assert reference_context(boundary) == {
        "status": "scope_changed",
        "user_questions": [],
        "retrieval_query": question,
    }


def test_scope_change_cannot_supply_old_names_as_clarification_choices(
    boundary: RoutingBoundary,
) -> None:
    boundary.claim = replace(
        boundary.claim,
        history=["OldSecretCache 和 OldSecretPool 的配置？"],
        scope_changed=True,
    )
    boundary.output = (
        '{"status":"needs_clarification","clarification":'
        '{"attribute":"TTL","options":["OldSecretCache","OldSecretPool"]}}'
        "\n请选择旧对象。"
    )
    with pytest.raises(AnswerProtocolError, match="澄清候选缺少本轮来源"):
        asyncio.run(collect(boundary, "请问它的 TTL 是多少？"))
    assert len(boundary.messages) == 1
    assert "OldSecret" not in str(boundary.messages)


@pytest.mark.parametrize("conversation", [False, True])
@pytest.mark.parametrize(
    "output,status",
    [
        (
            '{"status":"needs_clarification"}\n你指哪个缓存的TTL？',
            "needs_clarification",
        ),
        (
            '{"status":"insufficient_evidence"}\n没有缓存TTL的证据。',
            "insufficient_evidence",
        ),
        ('{"status":"answered"}\n缓存TTL为300秒。', "citation_invalid"),
        ('{"status":"answered"}\n缓存TTL为300秒 [E1]。', "citation_invalid"),
    ],
    ids=["ask-object", "missing-fact", "unreferenced-answer", "invented-reference"],
)
def test_empty_reference_search_allows_one_decision_but_never_valid_answer(
    boundary: RoutingBoundary, conversation: bool, output: str, status: str
) -> None:
    boundary.hits = []
    boundary.output = output
    question = "请问，它的缓存 TTL 是多少？"
    events = asyncio.run(collect(boundary, question, conversation=conversation))
    assert boundary.queries == [question] and len(boundary.messages) == 1
    assert payload(boundary)["evidence"] == []
    assert reference_context(boundary)["status"] == "missing"
    assert events[-1].data["status"] == status
    assert events[-1].data["citation_ids"] == []


@pytest.mark.parametrize("conversation", [False, True])
def test_empty_independent_search_retains_zero_model_calls(
    boundary: RoutingBoundary, conversation: bool
) -> None:
    boundary.hits = []
    question = "CacheWarmer 的缓存 TTL 是多少？"
    events = asyncio.run(collect(boundary, question, conversation=conversation))
    assert boundary.queries == [question]
    assert not boundary.messages
    assert events[-1].data["status"] == "insufficient_evidence"


def test_invalid_pending_selection_keeps_specific_notice_without_search(
    boundary: RoutingBoundary,
) -> None:
    pending = QuestionContext(
        question="AlphaCache 和 BetaCache 的 TTL，我想问它。",
        attribute="TTL",
        options=["AlphaCache", "BetaCache"],
    )
    boundary.claim = replace(boundary.claim, pending_target=pending)
    events = asyncio.run(collect(boundary, "9"))
    assert events[-1].data["status"] == "needs_clarification"
    assert "1. AlphaCache" in str(events[-1].data["answer"])
    assert "2. BetaCache" in str(events[-1].data["answer"])
    assert not boundary.queries and not boundary.messages


@pytest.mark.parametrize(
    "question",
    [
        "解释 CacheWarmer 的配置",
        "Explain CacheWarmer configuration",
        "New topic: PostgreSQL backups",
        "Switch topics: Redis persistence",
    ],
)
def test_complete_new_question_takes_precedence_over_pending_selection(
    boundary: RoutingBoundary, question: str
) -> None:
    boundary.claim = replace(
        boundary.claim,
        pending_target=QuestionContext(
            question="OldSecretCache 或 OldSecretPool 的TTL？",
            attribute="TTL",
            options=["OldSecretCache", "OldSecretPool"],
        ),
    )
    events = asyncio.run(collect(boundary, question))
    assert events[-1].data["status"] == "answered"
    assert boundary.queries == [question] and len(boundary.messages) == 1
    assert "OldSecret" not in str(boundary.messages)
    assert "confirmed_target" not in str(payload(boundary))


def test_generated_retrieval_query_is_not_a_clarification_candidate_source(
    boundary: RoutingBoundary,
) -> None:
    history = ["服务 v1.0缓存与备用缓存的配置是什么？"]
    boundary.claim = replace(boundary.claim, history=history)
    boundary.hits = [hit("备用缓存的配置需要单独核对。")]
    boundary.output = (
        '{"status":"needs_clarification","clarification":'
        '{"attribute":"配置","options":["服务 缓存","备用缓存"]}}'
        "\n请选择缓存。"
    )
    # 旧版本清理可生成新连续字串，但它不属于用户原话或本轮证据。
    with pytest.raises(AnswerProtocolError, match="澄清候选缺少本轮来源"):
        asyncio.run(collect(boundary, "那 v2.0 呢？"))
    assert len(boundary.messages) == 1
    assert "服务 缓存" in boundary.queries[0]
    assert "服务 缓存" not in history[0]


def test_history_only_clarification_preserves_source_dependencies_when_stored(
    boundary: RoutingBoundary,
) -> None:
    history = ["AlphaCache 和 BetaCache 各自多久过期？"]
    source = (uuid4(), uuid4())
    boundary.claim = replace(
        boundary.claim,
        history=history,
        history_sources={history[0]: [source]},
    )
    boundary.hits = []
    boundary.output = (
        '{"status":"needs_clarification","clarification":'
        '{"attribute":"TTL","options":["AlphaCache","BetaCache"]}}'
        "\n请选择缓存。"
    )
    events = asyncio.run(collect(boundary, "请问它的 TTL 是多少？"))
    assert len(boundary.queries) == 1 and len(boundary.messages) == 1
    assert payload(boundary)["evidence"] == []
    assert reference_context(boundary)["user_questions"] == history
    done = events[-1].data
    assert done["status"] == "needs_clarification" and done["citation_ids"] == []
    target = done["target_context"]
    assert isinstance(target, dict)
    assert target["source_dependencies"] == [
        {"document_id": str(source[0]), "generation_id": str(source[1])}
    ]
    assert len(boundary.finished) == 1
    assert boundary.finished[0][-1] == target


@pytest.mark.parametrize("status", ["answered", "insufficient_evidence"])
def test_natural_answer_keeps_history_source_dependencies_when_stored(
    boundary: RoutingBoundary, status: str
) -> None:
    history = ["AlphaCache 的 TTL 是多少？"]
    source = (uuid4(), uuid4())
    boundary.claim = replace(
        boundary.claim,
        history=history,
        history_sources={history[0]: [source]},
    )
    boundary.output = json.dumps({"status": status}) + "\n模拟正文 [E1]。"
    events = asyncio.run(collect(boundary, "请问它的 TTL 是多少？"))
    assert len(boundary.messages) == 1 and events[-1].data["status"] == status
    assert len(boundary.finished) == 1
    assert boundary.finished[0][-1] is None
    assert boundary.finish_keywords[0]["source_dependencies"] == (source,)


@pytest.mark.asyncio
async def test_turn_commit_cannot_cancel_delivery_of_done(
    boundary: RoutingBoundary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """把心跳精确安排在私有轮次提交后、执行记录写完前。"""
    loop = asyncio.get_running_loop()
    tick = asyncio.Event()
    stopped = Event()

    async def wait_for_tick(delay: float) -> None:
        watcher = asyncio.current_task()
        assert watcher is not None
        watcher.add_done_callback(lambda _: stopped.set())
        await tick.wait()

    def validate(*args: object) -> None:
        if boundary.finished:
            raise ConflictError("此轮问答已结束或过期")

    def persist(*args: object) -> None:
        if boundary.finished:
            loop.call_soon_threadsafe(tick.set)
            assert stopped.wait(2)

    monkeypatch.setattr(asyncio, "sleep", wait_for_tick)
    monkeypatch.setattr(private_store, "validate_turn", validate)
    monkeypatch.setattr(observation, "persist_trace", persist)
    actor, settings = uuid4(), Settings(_env_file=None)
    stream = turns.stream_task(
        boundary.engine,
        settings,
        actor,
        SecretStr("test"),
        ChatRequest("缓存 TTL 是多少？", [uuid4()], conversation_id=uuid4()),
    )
    source = observation.observe_answer(
        boundary.engine, settings, actor, uuid4(), stream
    )
    job = ChatRuntime().start(actor, source)
    events = [event async for event in job.events()]
    assert len(boundary.finished) == 1
    assert events[-1].event == "done" and events[-1].data["status"] == "answered"


@pytest.mark.parametrize("reply", ["9", "2"], ids=["invalid", "selected"])
def test_pending_history_source_is_rechecked_even_without_evidence_citations(
    boundary: RoutingBoundary, monkeypatch: pytest.MonkeyPatch, reply: str
) -> None:
    source = (uuid4(), uuid4())
    pending = QuestionContext(
        question="请问它的 TTL 是多少？",
        attribute="TTL",
        options=["AlphaCache", "BetaCache"],
        source_dependencies=[
            SourceDependency(document_id=source[0], generation_id=source[1])
        ],
    )
    # 模拟从持久JSON恢复；依赖不能因为上一轮没有本轮证据引用而消失。
    pending = QuestionContext.model_validate_json(pending.model_dump_json())
    boundary.claim = replace(
        boundary.claim,
        pending_target=pending,
        pending_sources=[source],
        pending_citations=[],
    )

    def reject_deleted_source(
        engine: Engine,
        actor_id: UUID,
        token: SecretStr,
        citations: Sequence[Citation],
        supporting_sources: Sequence[tuple[UUID, UUID]] = (),
    ) -> None:
        if source in supporting_sources:
            raise NotFoundError("历史来源已删除")

    monkeypatch.setattr(turns, "validate_access", reject_deleted_source)
    monkeypatch.setattr(service, "validate_access", reject_deleted_source)
    with pytest.raises(NotFoundError, match="历史来源已删除"):
        asyncio.run(collect(boundary, reply))
    assert not boundary.queries and not boundary.messages
