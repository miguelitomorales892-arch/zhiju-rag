"""在隔离 PostgreSQL 检查本人数据、历史来源复核与跨请求轮次锁。"""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient
from sqlalchemy import Engine, func, select, update
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.auth.service import resolve_session
from zhiju.chat import private_store as store
from zhiju.chat.clarification import QuestionContext
from zhiju.core.errors import ConflictError, NotFoundError
from zhiju.db.models import (
    Conversation,
    ConversationTurn,
    Document,
    KnowledgeBase,
    User,
)
from zhiju.knowledge_base import indexing

upload_context = _upload_context
index_context = _index_context


@pytest.mark.parametrize("visible", [False, True])
def test_history_dependency_without_body_citations_is_revalidated(
    visible: bool,
) -> None:
    """离线执行来源集合检查；数据库可见性查询仅用固定返回值替代。"""
    document, generation = uuid4(), uuid4()
    row = ConversationTurn(
        id=uuid4(),
        citations=[],
        target_context={
            "question": "A或B的超时？",
            "attribute": "超时",
            "options": ["A", "B"],
            "source_dependencies": [
                {"document_id": str(document), "generation_id": str(generation)}
            ],
        },
    )
    session = MagicMock(spec=Session)
    session.execute.return_value = [(document, generation)] if visible else []
    assert store._hidden_turns(session, [row]) == (set() if visible else {row.id})


def test_malformed_history_dependency_is_hidden() -> None:
    row = ConversationTurn(
        id=uuid4(),
        citations=[],
        target_context={
            "question": "A或B的超时？",
            "attribute": "超时",
            "options": ["A", "B"],
            "source_dependencies": [{"document_id": "invalid"}],
        },
    )
    assert store._hidden_turns(MagicMock(spec=Session), [row]) == {row.id}


@pytest.fixture
def offline_store_session(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """只替代数据库事务和身份前置，保留来源解析、过滤及轮次编排。"""
    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    monkeypatch.setattr(store, "Session", lambda *args, **kwargs: session)
    monkeypatch.setattr(store, "_actor", lambda *args, **kwargs: User(id=uuid4()))
    monkeypatch.setattr(store, "_validate_scope", lambda *args: None)
    monkeypatch.setattr(store, "_reap", lambda *args: None)
    monkeypatch.setattr(store, "_apply_memory", lambda *args: None)
    monkeypatch.setattr(store, "_memory_rows", lambda *args: [])
    monkeypatch.setattr(
        store, "_conversation", lambda *args, **kwargs: Conversation(id=uuid4())
    )
    return session


@pytest.mark.parametrize("status", ["answered", "failed", "cancelled"])
def test_history_hides_rewritten_choices_without_visible_sources(
    offline_store_session: MagicMock, status: str
) -> None:
    """被撤回的来源和未保存依赖的中断轮次都不能再展示来源中的实体。"""
    row = ConversationTurn(
        id=uuid4(),
        question="2",
        retrieval_question="用户确认对象：仅文档中出现的名称",
        status=status,
        citations=(
            [{"document_id": str(uuid4()), "generation_id": str(uuid4())}]
            if status == "answered"
            else []
        ),
    )
    offline_store_session.scalars.return_value = [row]
    offline_store_session.execute.return_value = []
    _, turns = store.read_conversation(MagicMock(spec=Engine), uuid4(), uuid4(), 0, 50)
    assert turns[0].question == "2" and turns[0].retrieval_question == ""
    assert turns[0].status == ("source_unavailable" if status == "answered" else status)


def test_history_and_pending_keep_transitive_dependencies_offline(
    offline_store_session: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = offline_store_session
    direct, inherited, persisted = (
        (uuid4(), uuid4()),
        (uuid4(), uuid4()),
        (uuid4(), uuid4()),
    )
    session.execute.return_value = [direct, inherited, persisted]
    target = QuestionContext.model_validate(
        {
            "question": "A或B的超时？",
            "attribute": "超时",
            "options": ["A", "B"],
            "selected": "B",
            "source_dependencies": [
                {"document_id": str(inherited[0]), "generation_id": str(inherited[1])}
            ],
        }
    )
    row = ConversationTurn(
        id=uuid4(),
        question="2",
        retrieval_question=target.query(),
        scope={},
        status="answered",
        citations=[{"document_id": str(direct[0]), "generation_id": str(direct[1])}],
        target_context=target.model_dump(mode="json"),
        source_dependencies=[
            {"document_id": str(persisted[0]), "generation_id": str(persisted[1])}
        ],
    )
    monkeypatch.setattr(store, "_recent", lambda *args: [row])
    prepared = store.begin_turn(MagicMock(spec=Engine), uuid4(), uuid4(), "它呢", {})
    assert prepared.history == [target.query()]
    assert set(prepared.history_sources[target.query()]) == {
        direct,
        inherited,
        persisted,
    }

    row.status = "needs_clarification"
    row.target_context = target.model_copy(update={"selected": None}).model_dump(
        mode="json"
    )
    pending = store.begin_turn(MagicMock(spec=Engine), uuid4(), uuid4(), "2", {})
    assert pending.pending_target is not None
    assert set(pending.pending_sources) == {inherited, persisted}
    assert pending.pending_citations == row.citations
    assert not pending.history and not pending.history_sources

    session.execute.return_value = [direct]
    hidden = store.begin_turn(MagicMock(spec=Engine), uuid4(), uuid4(), "2", {})
    assert hidden.pending_target is None and not hidden.pending_sources
    assert not hidden.history_sources


@pytest.mark.parametrize("visible", [False, True])
def test_finish_checks_history_dependency_and_serializes_uuid_offline(
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    visible: bool,
) -> None:
    document, generation = uuid4(), uuid4()
    target = QuestionContext.model_validate(
        {
            "question": "A或B的超时？",
            "attribute": "超时",
            "options": ["A", "B"],
            "source_dependencies": [
                {"document_id": str(document), "generation_id": str(generation)}
            ],
        }
    )
    row = ConversationTurn(id=uuid4(), scope={}, citations=[])
    monkeypatch.setattr(store, "_running", lambda *args: row)
    offline_store_session.execute.return_value = (
        [(document, generation)] if visible else []
    )
    empty_citations: list[dict[str, object]] = []
    arguments = (
        MagicMock(spec=Engine),
        uuid4(),
        row.id,
        target.question,
        "needs_clarification",
        target.notice(),
        empty_citations,
        target.model_dump(),
    )
    if not visible:
        with pytest.raises(NotFoundError, match="来源"):
            store.finish_turn(*arguments)
    else:
        store.finish_turn(*arguments)
        assert row.citations == []
        assert row.target_context == target.model_dump(mode="json")


def test_ordinary_answer_history_dependency_is_not_lost_without_target() -> None:
    document, generation = uuid4(), uuid4()
    row = ConversationTurn(id=uuid4(), citations=[], target_context=None)
    row.source_dependencies = [
        {"document_id": str(document), "generation_id": str(generation)}
    ]
    session = MagicMock(spec=Session)
    session.execute.return_value = []
    assert store._hidden_turns(session, [row]) == {row.id}


@pytest.mark.parametrize("status", ["answered", "insufficient_evidence"])
@pytest.mark.parametrize("visible", [False, True])
def test_ordinary_answer_persists_and_revalidates_dependencies_offline(
    offline_store_session: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    visible: bool,
) -> None:
    pair = (uuid4(), uuid4())
    row = ConversationTurn(id=uuid4(), scope={}, citations=[], target_context=None)
    monkeypatch.setattr(store, "_running", lambda *args: row)
    offline_store_session.execute.return_value = [pair] if visible else []

    def finish() -> None:
        store.finish_turn(
            MagicMock(spec=Engine),
            uuid4(),
            row.id,
            "它的超时",
            status,
            "本轮答复",
            [],
            source_dependencies=[pair],
        )

    if not visible:
        with pytest.raises(NotFoundError, match="来源"):
            finish()
    else:
        finish()
        assert row.target_context is None and row.citations == []
        assert row.source_dependencies == [
            {"document_id": str(pair[0]), "generation_id": str(pair[1])}
        ]


def _actor(c: UploadContext, headers: dict[str, str]) -> UUID:
    return resolve_session(c.engine, headers["Authorization"].split()[1]).id


def test_owner_isolation_for_conversations_and_memories(
    upload_context: UploadContext,
) -> None:
    c = upload_context
    conv = c.client.post("/conversations", headers=c.member, json={"title": "私人会话"})
    assert conv.status_code == 201
    path = "/conversations/" + conv.json()["id"]
    assert (
        c.client.patch(path, headers=c.member, json={"title": " 调试记录 "}).json()[
            "title"
        ]
        == "调试记录"
    )
    memory = c.client.post(
        "/memories", headers=c.member, json={"content": "我的工作环境是 Windows"}
    )
    assert memory.status_code == 201
    memory_path = "/memories/" + memory.json()["id"]
    for headers in (c.other, c.admin):
        assert c.client.get("/conversations", headers=headers).json() == []
        assert c.client.get("/memories", headers=headers).json() == {
            "auto_enabled": True,
            "items": [],
        }
        assert c.client.get(path, headers=headers).status_code == 404
        assert (
            c.client.patch(path, headers=headers, json={"title": "替换"}).status_code
            == 404
        )
        assert c.client.delete(path, headers=headers).status_code == 404
        assert (
            c.client.patch(
                memory_path, headers=headers, json={"content": "替换"}
            ).status_code
            == 404
        )
        assert c.client.delete(memory_path, headers=headers).status_code == 404
        with pytest.raises(NotFoundError):
            store.begin_turn(
                c.engine, _actor(c, headers), UUID(conv.json()["id"]), "问题", {}
            )
    assert c.client.get(path, headers=c.member).json()["turns"] == []
    assert (
        c.client.post(
            "/memories", headers=c.member, json={"content": "我的密码是 example"}
        ).status_code
        == 422
    )
    assert (
        c.client.patch(
            memory_path, headers=c.member, json={"content": "工作环境是 Linux"}
        ).status_code
        == 200
    )
    assert c.client.delete(memory_path, headers=c.member).status_code == 204
    assert c.client.delete(path, headers=c.member).status_code == 204


def test_personal_memory_writes_switch_and_cross_conversation_lookup(
    upload_context: UploadContext,
) -> None:
    c = upload_context
    actor = _actor(c, c.member)
    first = store.create_conversation(c.engine, actor, "首次").id
    second = store.create_conversation(c.engine, actor, "另一个会话").id

    def ask(question: str, conv: UUID = first) -> store.PreparedTurn:
        turn = store.begin_turn(
            c.engine, actor, conv, question, {"knowledge_base_ids": [str(c.kb)]}
        )
        store.finish_turn(
            c.engine, actor, turn.id, question, "answered", "模型回答：我偏好红色", []
        )
        return turn

    assert store.read_memories(c.engine, actor) == (True, [])
    ask("我长期使用 Ubuntu，怎样安装？")
    assert "保存" in str(ask("请记住：我偏好表格回答").memory_notice)
    assert ask("如何在我的系统上安装？", second).memories == ["我长期使用 Ubuntu"]
    assert ask("请按我的偏好组织回答", second).memories == ["我偏好表格回答"]
    assert not ask("设备保修几年？", second).memories

    store.set_auto_memory(c.engine, actor, False)
    ask("我的开发环境是 Windows")
    assert "保存" in str(ask("记住这个").memory_notice)
    assert "未保存" in str(ask("记住：我的密码是 example").memory_notice)
    enabled, memories = store.read_memories(c.engine, actor)
    assert not enabled
    assert {(row.source, row.content) for row in memories} == {
        ("auto", "我长期使用 Ubuntu"),
        ("explicit", "我偏好表格回答"),
        ("explicit", "我的开发环境是 Windows"),
    }
    for row in memories:
        store.delete_memory(c.engine, actor, row.id)
    assert ask("如何在我的系统上安装？", second).memories == []
    store.set_auto_memory(c.engine, actor, True)
    ask("我的开发环境是 Debian")
    assert store.read_memories(c.engine, actor)[1][0].content == "我的开发环境是 Debian"
    assert store.read_memories(c.engine, _actor(c, c.other)) == (True, [])


def test_turn_fencing_expiry_contiguous_scope_and_paging(
    upload_context: UploadContext,
) -> None:
    c = upload_context
    actor = _actor(c, c.member)
    conv = store.create_conversation(c.engine, actor, "轮次").id
    gate = Barrier(2)
    scope_a: dict[str, object] = {"knowledge_base_ids": [str(c.kb)], "v": "A"}
    scope_b: dict[str, object] = {"knowledge_base_ids": [str(c.kb)], "v": "B"}

    def start() -> UUID | None:
        gate.wait(timeout=4)
        try:
            return store.begin_turn(c.engine, actor, conv, "第一次", scope_a).id
        except ConflictError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [
            future.result(timeout=10)
            for future in [pool.submit(start), pool.submit(start)]
        ]
    assert outcomes.count(None) == 1
    active = next(item for item in outcomes if item is not None)
    with pytest.raises(NotFoundError):
        store.validate_turn(c.engine, _actor(c, c.other), active)
    with c.engine.begin() as conn:
        conn.execute(
            update(ConversationTurn)
            .where(ConversationTurn.id == active)
            .values(lease_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    retry = store.begin_turn(c.engine, actor, conv, "第二次", scope_a)
    assert not retry.history
    with pytest.raises(ConflictError):
        store.finish_turn(c.engine, actor, active, "旧轮", "answered", "旧答案", [])
    store.finish_turn(
        c.engine, actor, retry.id, "重写问题", "answered", "模型错误答案", []
    )
    same = store.begin_turn(c.engine, actor, conv, "然后呢", scope_a)
    assert same.history == ["第二次"]
    store.finish_turn(c.engine, actor, same.id, "然后呢", "cancelled", "部分答案", [])
    changed = store.begin_turn(c.engine, actor, conv, "版本B", scope_b)
    assert changed.scope_changed and not changed.history
    store.finish_turn(c.engine, actor, changed.id, "版本B", "answered", "B", [])
    restored = store.begin_turn(c.engine, actor, conv, "回到A", scope_a)
    assert restored.scope_changed and not restored.history
    _, past = store.read_conversation(c.engine, actor, conv, 2, 2)
    assert [t.question for t in past] == ["第二次", "然后呢"]
    assert past[0].retrieval_question == "重写问题"
    assert (past[1].answer, past[1].status) == ("", "cancelled")
    store.delete_conversation(c.engine, actor, conv)
    with pytest.raises(NotFoundError):
        store.validate_turn(c.engine, actor, restored.id)
    with c.engine.connect() as conn:
        assert (
            conn.scalar(
                select(func.count())
                .select_from(ConversationTurn)
                .where(ConversationTurn.conversation_id == conv)
            )
            == 0
        )


def test_history_redacts_unavailable_sources_and_rewrite_context(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    actor = _actor(c, c.member)
    generation = enqueue(c, b"Original public material")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    conv = store.create_conversation(c.engine, actor, "来源").id
    turn = store.begin_turn(
        c.engine, actor, conv, "产品参数是什么", {"knowledge_base_ids": [str(c.kb)]}
    )
    citation: dict[str, object] = {
        "document_id": generation["document_id"],
        "generation_id": generation["id"],
        "text": "Original public material",
    }
    store.finish_turn(
        c.engine, actor, turn.id, "参数", "answered", "历史答案", [citation]
    )
    path = f"/conversations/{conv}"
    visible = c.client.get(path, headers=c.member).json()["turns"][0]
    assert visible["answer"] == "历史答案" and visible["citations"] == [citation]
    with c.engine.begin() as conn:
        conn.execute(
            update(Document)
            .where(Document.id == UUID(str(generation["document_id"])))
            .values(status="deleting")
        )
    hidden = c.client.get(path, headers=c.member).json()["turns"][0]
    assert (hidden["answer"], hidden["citations"], hidden["status"]) == (
        "",
        [],
        "source_unavailable",
    )
    assert not store.begin_turn(
        c.engine, actor, conv, "它呢", {"knowledge_base_ids": [str(c.kb)]}
    ).history


def test_invalid_scope_cannot_write_a_turn_or_personal_memory(
    upload_context: UploadContext,
) -> None:
    c = upload_context
    actor = _actor(c, c.member)
    conv = store.create_conversation(c.engine, actor, "范围检查").id
    valid_scope: dict[str, object] = {"knowledge_base_ids": [str(c.kb)]}
    invalid_scopes: list[dict[str, object]] = [
        {},
        {"knowledge_base_ids": [str(c.kb), str(uuid4())]},
        {**valid_scope, "generation_ids": [str(uuid4())]},
    ]
    for scope in invalid_scopes:
        with pytest.raises(NotFoundError):
            store.begin_turn(c.engine, actor, conv, "请记住：我喜欢表格", scope)
    turn = store.begin_turn(c.engine, actor, conv, "它呢？", valid_scope)
    with c.engine.begin() as conn:
        conn.execute(
            update(KnowledgeBase)
            .where(KnowledgeBase.id == c.kb)
            .values(status="archived")
        )
    with pytest.raises(NotFoundError):
        store.validate_turn(c.engine, actor, turn.id)
    with pytest.raises(NotFoundError):
        store.finish_turn(
            c.engine, actor, turn.id, "它呢？", "needs_clarification", "说明对象", []
        )
    store.finish_turn(c.engine, actor, turn.id, "它呢？", "failed", "", [])
    with pytest.raises(NotFoundError):
        store.begin_turn(c.engine, actor, conv, "请记住：我喜欢表格", valid_scope)
    _, turns = store.read_conversation(c.engine, actor, conv, 0, 50)
    assert len(turns) == 1 and turns[0].status == "failed"
    assert store.read_memories(c.engine, actor) == (True, [])


@pytest.mark.parametrize("status", ["answered", "insufficient_evidence"])
def test_ordinary_turn_dependency_roundtrip_and_revocation(
    index_context: tuple[UploadContext, QdrantClient], status: str
) -> None:
    context, _ = index_context
    actor = resolve_session(
        context.engine, context.member["Authorization"].split()[1]
    ).id
    generation = enqueue(context, b"Dependency source used to interpret a topic.")
    indexing.process_index(
        context.engine, context.settings, UUID(str(generation["id"]))
    )
    pair = (UUID(str(generation["document_id"])), UUID(str(generation["id"])))
    scope: dict[str, object] = {"knowledge_base_ids": [str(context.kb)]}
    conversation = store.create_conversation(context.engine, actor, "普通来源依赖").id
    question = "先前那个服务的超时参数？"
    turn = store.begin_turn(context.engine, actor, conversation, question, scope)
    store.finish_turn(
        context.engine,
        actor,
        turn.id,
        question,
        status,
        "普通答案",
        [],
        source_dependencies=(pair,),
    )
    with Session(context.engine) as session:
        stored = session.get(ConversationTurn, turn.id)
        assert stored is not None and stored.target_context is None
        assert stored.citations == []
        assert stored.source_dependencies == [
            {"document_id": str(pair[0]), "generation_id": str(pair[1])}
        ]
    following = store.begin_turn(context.engine, actor, conversation, "它呢？", scope)
    assert following.history_sources[question] == [pair]
    store.finish_turn(
        context.engine, actor, following.id, "它呢？", "cancelled", "", []
    )
    with context.engine.begin() as connection:
        connection.execute(
            update(Document).where(Document.id == pair[0]).values(status="deleted")
        )
    _, rows = store.read_conversation(context.engine, actor, conversation, 0, 20)
    hidden = next(row for row in rows if row.id == turn.id)
    assert hidden.status == "source_unavailable" and hidden.answer == ""
    blocked = store.begin_turn(context.engine, actor, conversation, "它呢？", scope)
    assert not blocked.history and not blocked.history_sources
    with pytest.raises(NotFoundError, match="来源"):
        store.finish_turn(
            context.engine,
            actor,
            blocked.id,
            "它呢？",
            status,
            "不得保存",
            [],
            source_dependencies=(pair,),
        )
    store.finish_turn(context.engine, actor, blocked.id, "它呢？", "failed", "", [])
