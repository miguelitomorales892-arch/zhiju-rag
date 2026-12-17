"""本人会话、轮次租约与个人记忆。所有权过滤适用于普通账号和管理员。"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Engine, Select, func, select, update
from sqlalchemy.orm import Session

from zhiju.chat.clarification import (
    QuestionContext,
    SourceDependency,
    resolve_selection,
)
from zhiju.chat.followups import is_correction, is_new_question, shares_source_topic
from zhiju.chat.memory_policy import (
    auto_content,
    clean_memory,
    declines_memory_write,
    explicit_content,
    relevant_memories,
    split_memory_request,
)
from zhiju.core.errors import ConflictError, ForbiddenError, NotFoundError
from zhiju.db.models import (
    Conversation,
    ConversationTurn,
    Document,
    DocumentUpload,
    IndexGeneration,
    KnowledgeBase,
    PersonalMemory,
    User,
)
from zhiju.knowledge_base.retrieval import _lock_libraries

_LEASE = timedelta(minutes=5)
_MAX_MEMORIES = 200


@dataclass(frozen=True)
class PreparedTurn:
    """history 按最近问题在前排列，仅提供连续同范围的用户原问。"""

    id: UUID
    history: list[str]
    memories: list[str]
    scope_changed: bool
    memory_notice: str | None
    pending_target: QuestionContext | None = None
    pending_citations: list[dict[str, object]] = field(default_factory=list)
    # 历史来源只用于权限复核，不作为本轮正文证据或引用。
    history_sources: dict[str, list[tuple[UUID, UUID]]] = field(default_factory=dict)
    pending_sources: list[tuple[UUID, UUID]] = field(default_factory=list)
    # None 表示没有待补问；空元组表示链缺环/超限，不能使用半截条件。
    clarification_history: tuple[str, ...] | None = None
    clarification_sources: list[tuple[UUID, UUID]] = field(default_factory=list)
    history_is_chain: bool = False
    source_topic: bool = False


def _actor(session: Session, actor_id: UUID, *, write: bool = False) -> User:
    actor = session.scalar(
        select(User)
        .where(User.id == actor_id, User.is_active)
        .with_for_update(read=not write)
    )
    if actor is None:
        raise ForbiddenError("账号不可用")
    return actor


def _conversation(
    session: Session, actor_id: UUID, conversation_id: UUID, *, write: bool = False
) -> Conversation:
    row = session.scalar(
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.owner_id == actor_id)
        .with_for_update(read=not write)
    )
    if row is None:
        raise NotFoundError("会话不存在")
    return row


def create_conversation(engine: Engine, actor_id: UUID, title: str) -> Conversation:
    """创建未指定检索范围的空会话。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        _actor(session, actor_id)
        row = Conversation(owner_id=actor_id, title=title, scope={})
        session.add(row)
        return row


def list_conversations(
    engine: Engine, actor_id: UUID, offset: int, limit: int
) -> list[Conversation]:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        _actor(session, actor_id)
        return list(
            session.scalars(
                select(Conversation)
                .where(Conversation.owner_id == actor_id)
                .order_by(Conversation.updated_at.desc(), Conversation.id)
                .offset(offset)
                .limit(limit)
            )
        )


def rename_conversation(
    engine: Engine, actor_id: UUID, conversation_id: UUID, title: str
) -> Conversation:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        _actor(session, actor_id)
        row = _conversation(session, actor_id, conversation_id, write=True)
        row.title = title
        session.flush()
        session.refresh(row)
        return row


def delete_conversation(engine: Engine, actor_id: UUID, conversation_id: UUID) -> None:
    """删除全部轮次，独立保存的个人记忆仍由本人管理。"""
    with Session(engine) as session, session.begin():
        _actor(session, actor_id)
        session.delete(_conversation(session, actor_id, conversation_id, write=True))


def _recent(
    session: Session, conversation_id: UUID, offset: int, limit: int
) -> list[ConversationTurn]:
    return list(
        session.scalars(
            select(ConversationTurn)
            .where(ConversationTurn.conversation_id == conversation_id)
            .order_by(ConversationTurn.created_at.desc(), ConversationTurn.id)
            .offset(offset)
            .limit(limit)
        )
    )


def _visible_sources(ids: set[UUID]) -> Select[UUID, UUID]:
    """只取当前仍可打开原文的文档、代次对，与原文接口采用相同数据条件。"""
    return (
        select(Document.id, IndexGeneration.id)
        .join(IndexGeneration, IndexGeneration.document_id == Document.id)
        .join(KnowledgeBase, KnowledgeBase.id == Document.knowledge_base_id)
        .join(DocumentUpload, DocumentUpload.id == IndexGeneration.upload_id)
        .where(
            IndexGeneration.id.in_(ids),
            IndexGeneration.status.in_(("published", "retired")),
            Document.status == "active",
            KnowledgeBase.status == "active",
            DocumentUpload.knowledge_base_id == Document.knowledge_base_id,
            DocumentUpload.status == "parsed",
            DocumentUpload.parsed_text.is_not(None),
        )
    )


def _scope_ids(scope: dict[str, object], key: str) -> set[UUID]:
    values = scope.get(key, [])
    if not isinstance(values, list):
        raise NotFoundError("所选范围无效")
    try:
        return {UUID(str(value)) for value in values}
    except ValueError:
        raise NotFoundError("所选范围无效") from None


def _validate_scope(session: Session, scope: dict[str, object]) -> None:
    """包括不走检索的回执在内，每次领取都先按公共库访问策略核对全部选择。"""
    libraries = _scope_ids(scope, "knowledge_base_ids")
    if not libraries or set(_lock_libraries(session, list(libraries))) != libraries:
        raise NotFoundError("所选知识库不可用")
    generations = _scope_ids(scope, "generation_ids")
    if generations:
        rows = session.execute(
            _visible_sources(generations).where(
                Document.knowledge_base_id.in_(libraries)
            )
        )
        if generations != {row[1] for row in rows}:
            raise NotFoundError("所选代次已删除或超出所选范围")


def _dependency_sources(turn: ConversationTurn) -> set[tuple[UUID, UUID]]:
    """兼容旧澄清元数据，所有终态均从独立列继承来源而不伪造引用。"""
    dependencies = turn.source_dependencies
    # 新建但尚未flush的ORM实例还未应用默认值；旧澄清依赖仍另行读取。
    if dependencies is None:
        dependencies = []
    if not isinstance(dependencies, list):
        raise ValueError("历史来源依赖必须为列表")
    sources: set[tuple[UUID, UUID]] = set()
    for item in dependencies:
        source = SourceDependency.model_validate(item)
        sources.add((source.document_id, source.generation_id))
    if turn.target_context is not None:
        context = QuestionContext.model_validate(turn.target_context)
        sources.update(
            (source.document_id, source.generation_id)
            for source in context.source_dependencies
        )
    return sources


def _turn_sources(turn: ConversationTurn) -> set[tuple[UUID, UUID]]:
    """正文引用与历史派生依赖共同约束可见性，依赖只保存来源身份。"""
    return _dependency_sources(turn) | {
        (UUID(str(item["document_id"])), UUID(str(item["generation_id"])))
        for item in turn.citations
    }


def _hidden_turns(session: Session, turns: list[ConversationTurn]) -> set[UUID]:
    """按整页批量复核来源。历史允许读取仍开放的已发布/退役代次，与原文接口一致。"""
    sources: dict[UUID, set[tuple[UUID, UUID]]] = {}
    hidden: set[UUID] = set()
    for turn in turns:
        try:
            sources[turn.id] = _turn_sources(turn)
        except KeyError, ValueError, TypeError:
            hidden.add(turn.id)
    generation_ids = {g for pairs in sources.values() for _, g in pairs}
    if generation_ids:
        visible = {
            (doc, generation)
            for doc, generation in session.execute(_visible_sources(generation_ids))
        }
        hidden.update(
            key for key, pairs in sources.items() if not pairs.issubset(visible)
        )
    return hidden


def _reap(session: Session, conversation_id: UUID, now: datetime) -> None:
    session.execute(
        update(ConversationTurn)
        .where(
            ConversationTurn.conversation_id == conversation_id,
            ConversationTurn.status == "running",
            ConversationTurn.lease_until <= now,
        )
        .values(status="failed", lease_until=None)
    )


def read_conversation(
    engine: Engine, actor_id: UUID, conversation_id: UUID, offset: int, limit: int
) -> tuple[Conversation, list[ConversationTurn]]:
    """按最新轮次进行分页，页内正序；失效答案和证据一并屏蔽。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        _actor(session, actor_id)
        conversation = _conversation(session, actor_id, conversation_id)
        _reap(session, conversation_id, datetime.now(UTC))
        turns = _recent(session, conversation_id, offset, limit)
        hidden = _hidden_turns(session, turns)
        for turn in turns:
            if turn.id in hidden or turn.status in ("failed", "cancelled"):
                # 改写可能包含来源里的候选名，旧中断轮没有可复核的来源依赖。
                # 只处理访问视图，来源重新开放后仍可读取已完成的原始记录。
                session.expunge(turn)
                turn.retrieval_question = ""
                turn.answer, turn.citations, turn.target_context = "", [], None
                if turn.id in hidden:
                    turn.status = "source_unavailable"
        return conversation, list(reversed(turns))


def _memory_rows(session: Session, actor_id: UUID) -> list[PersonalMemory]:
    return list(
        session.scalars(
            select(PersonalMemory)
            .where(PersonalMemory.owner_id == actor_id)
            .order_by(PersonalMemory.updated_at.desc(), PersonalMemory.id)
        )
    )


def _save(
    session: Session, actor_id: UUID, content: str, source: str
) -> PersonalMemory:
    """调用方持账号写锁，确保重复保存与条目上限在跨会话并发时依然有效。"""
    content = clean_memory(content)
    existing = session.scalar(
        select(PersonalMemory).where(
            PersonalMemory.owner_id == actor_id, PersonalMemory.content == content
        )
    )
    if existing is not None:
        if source == "explicit":
            existing.source = source
        return existing
    count = session.scalar(
        select(func.count())
        .select_from(PersonalMemory)
        .where(PersonalMemory.owner_id == actor_id)
    )
    if count is not None and count >= _MAX_MEMORIES:
        raise ConflictError("个人记忆已满，可删除旧条目后再保存")
    row = PersonalMemory(owner_id=actor_id, content=content, source=source)
    session.add(row)
    return row


def read_memories(engine: Engine, actor_id: UUID) -> tuple[bool, list[PersonalMemory]]:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        actor = _actor(session, actor_id)
        return actor.auto_memory_enabled, _memory_rows(session, actor_id)


def set_auto_memory(engine: Engine, actor_id: UUID, enabled: bool) -> None:
    """开关只影响以后的自动写入；用户可以继续显式保存及管理条目。"""
    with Session(engine) as session, session.begin():
        _actor(session, actor_id, write=True).auto_memory_enabled = enabled


def save_memory(engine: Engine, actor_id: UUID, content: str) -> PersonalMemory:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        _actor(session, actor_id, write=True)
        row = _save(session, actor_id, content, "explicit")
        session.flush()
        session.refresh(row)
        return row


def _memory(session: Session, actor_id: UUID, memory_id: UUID) -> PersonalMemory:
    row = session.scalar(
        select(PersonalMemory).where(
            PersonalMemory.owner_id == actor_id, PersonalMemory.id == memory_id
        )
    )
    if row is None:
        raise NotFoundError("个人记忆不存在")
    return row


def edit_memory(
    engine: Engine, actor_id: UUID, memory_id: UUID, content: str
) -> PersonalMemory:
    with Session(engine, expire_on_commit=False) as session, session.begin():
        _actor(session, actor_id, write=True)
        row = _memory(session, actor_id, memory_id)
        content = clean_memory(content)
        if session.scalar(
            select(PersonalMemory.id).where(
                PersonalMemory.owner_id == actor_id,
                PersonalMemory.content == content,
                PersonalMemory.id != memory_id,
            )
        ):
            raise ConflictError("相同记忆已存在")
        row.content, row.source = content, "explicit"
        session.flush()
        session.refresh(row)
        return row


def delete_memory(engine: Engine, actor_id: UUID, memory_id: UUID) -> None:
    with Session(engine) as session, session.begin():
        _actor(session, actor_id, write=True)
        session.delete(_memory(session, actor_id, memory_id))


def _apply_memory(
    session: Session, actor: User, question: str, previous: str | None
) -> str | None:
    explicit = explicit_content(question)
    if explicit is not None:
        if declines_memory_write(question):
            return "本条内容未写入个人记忆。"
        explicit, has_question = split_memory_request(explicit)
        content = explicit or (auto_content(previous) if previous else None)
        if not content:
            return "请明确告诉我要记住的内容。"
        try:
            _save(session, actor.id, content, "explicit")
        except ValueError:
            return "内容过长或含敏感信息，未保存为个人记忆。"
        except ConflictError as exc:
            return str(exc)
        return None if has_question else "已保存到你的个人记忆。"
    if actor.auto_memory_enabled and (fact := auto_content(question)):
        try:
            _save(session, actor.id, fact, "auto")
        except ConflictError:
            # 自动提取达到容量不能阻断普通问答。
            pass
    return None


def _evidence_scope(scope: dict[str, object]) -> dict[str, object]:
    """检索策略不改变证据范围；兼容未保存 deep_search 字段的历史轮次。"""
    return {key: value for key, value in scope.items() if key != "deep_search"}


def _uses_question_history(turn: ConversationTurn) -> bool:
    """识别本系统的追问改写或已确认目标，普通检索改写不代表历史依赖。"""
    return bool(turn.target_context) or turn.retrieval_question.endswith(
        f"\n追问：{turn.question}"
    )


def _question_chain(
    recent: Sequence[ConversationTurn],
    scope: dict[str, object],
    hidden: set[UUID],
) -> tuple[tuple[str, ...] | None, list[tuple[UUID, UUID]]]:
    """从实际轮次恢复任务原问链；检索串只标示依赖，不充当用户原话。"""
    questions: list[str] = []
    sources: set[tuple[UUID, UUID]] = set()
    for turn in recent:
        if _evidence_scope(turn.scope) != scope or turn.id in hidden:
            break
        if turn.status in ("failed", "cancelled"):
            # 已改口或另起任务的失败请求也不能重新唤起被放弃的选项。
            if is_correction(turn.question) or is_new_question(turn.question):
                break
            continue
        if (
            turn.status
            not in (
                "needs_clarification",
                "answered",
                "conflicting_evidence",
                "insufficient_evidence",
            )
            or explicit_content(turn.question) is not None
        ):
            break
        questions.append(turn.question)
        if len(questions) > 6 or len("；".join(questions)) > 1200:
            return (), []
        sources.update(_turn_sources(turn))
        # 开放补问保守追溯；已回答的普通检索改写仍是自足原问。
        # 不读取或复制任何 assistant 正文或生成的检索串。
        if turn.retrieval_question == turn.question or (
            turn.status != "needs_clarification" and not _uses_question_history(turn)
        ):
            return tuple(questions), sorted(sources)
    return ((), []) if questions else (None, [])


def begin_turn(
    engine: Engine,
    actor_id: UUID,
    conversation_id: UUID,
    question: str,
    scope: dict[str, object],
) -> PreparedTurn:
    """原子领取轮次，加载有界连续历史，完成一次个人记忆提取与筛选。"""
    with Session(engine) as session, session.begin():
        actor = _actor(session, actor_id, write=True)
        conversation = _conversation(session, actor_id, conversation_id, write=True)
        _validate_scope(session, scope)
        now = datetime.now(UTC)
        _reap(session, conversation_id, now)
        recent = _recent(session, conversation_id, 0, 8)
        if any(t.status == "running" for t in recent):
            raise ConflictError("此会话已有回答正在生成")
        current_scope = _evidence_scope(scope)
        changed = bool(recent and _evidence_scope(recent[0].scope) != current_scope)
        hidden = _hidden_turns(session, recent)
        question_chain, question_sources = _question_chain(
            recent, current_scope, hidden
        )
        latest_completed = next(
            (turn for turn in recent if turn.status not in ("failed", "cancelled")),
            None,
        )
        clarification_history = (
            question_chain
            if latest_completed and latest_completed.status == "needs_clarification"
            else None
        )
        clarification_sources = question_sources if clarification_history else []
        pending = None
        pending_citations: list[dict[str, object]] = []
        pending_sources: list[tuple[UUID, UUID]] = []
        interrupted_questions: list[str] = []
        # 仅承接最近未消费的澄清；失败/取消可重选，但不跨范围或来源失效。
        for previous_turn in recent:
            if (
                _evidence_scope(previous_turn.scope) != current_scope
                or previous_turn.id in hidden
            ):
                break
            if previous_turn.status in ("failed", "cancelled"):
                interrupted_questions.append(previous_turn.question)
                continue
            if (
                previous_turn.status == "needs_clarification"
                and previous_turn.target_context
            ):
                pending = QuestionContext.model_validate(previous_turn.target_context)
                # 失败/取消的选择允许重试；新任务即使失败也已经结束旧澄清。
                if any(
                    resolve_selection(question, pending) is None
                    for question in interrupted_questions
                ):
                    pending = None
                    break
                pending_citations = previous_turn.citations
                pending_sources = sorted(_dependency_sources(previous_turn))
            break
        history: list[str] = []
        history_sources: dict[str, list[tuple[UUID, UUID]]] = {}
        source_topic = False
        for turn in recent:
            if _evidence_scope(turn.scope) != current_scope or turn.id in hidden:
                break
            if turn.status in ("failed", "cancelled") and (
                is_correction(turn.question) or is_new_question(turn.question)
            ):
                break
            if (
                turn.status
                in ("answered", "conflicting_evidence", "insufficient_evidence")
                and explicit_content(turn.question) is None
            ):
                previous_question = (
                    turn.retrieval_question if turn.target_context else turn.question
                )
                if not history and turn is latest_completed and not turn.target_context:
                    # 只用上轮正文的引用编号定位已授权段落，不复制旧回答或来源到新证据。
                    source_topic = shares_source_topic(
                        question,
                        [
                            str(item["text"])
                            for item in turn.citations
                            if item.get("text") and f"[{item['id']}]" in turn.answer
                        ],
                    )
                history.append(previous_question)
                # 同字原问可能出现多次；保守合并，避免字典覆盖丢失来源链。
                history_sources[previous_question] = sorted(
                    set(history_sources.get(previous_question, []))
                    | _turn_sources(turn)
                )
        # 补问完成后的再次追问/纠正仍需要同一条真实原问链，不能把最后的
        # "v2" 或实体名误当成自足任务；只有当前有指代/纠正信号时才消费。
        history_is_chain = bool(
            latest_completed
            and latest_completed.status
            in ("answered", "conflicting_evidence", "insufficient_evidence")
            and _uses_question_history(latest_completed)
            and (not latest_completed.target_context or is_correction(question))
            and question_chain is not None
        )
        if history_is_chain:
            history = list(question_chain or ())
            history_sources = {question: question_sources for question in history}
        previous = (
            recent[0].question
            if recent and not changed and recent[0].id not in hidden
            else None
        )
        notice = _apply_memory(session, actor, question, previous)
        memories = relevant_memories(
            question, [row.content for row in _memory_rows(session, actor_id)]
        )
        turn = ConversationTurn(
            conversation_id=conversation_id,
            question=question,
            scope=scope,
            status="running",
            retrieval_question=question,
            answer="",
            citations=[],
            created_at=now,
            lease_until=now + _LEASE,
        )
        conversation.scope, conversation.updated_at = scope, now
        session.add(turn)
        session.flush()
        return PreparedTurn(
            turn.id,
            history,
            memories,
            changed,
            notice,
            pending,
            pending_citations,
            history_sources,
            pending_sources,
            clarification_history,
            clarification_sources,
            history_is_chain,
            source_topic,
        )


def _running(session: Session, actor_id: UUID, turn_id: UUID) -> ConversationTurn:
    turn = session.scalar(
        select(ConversationTurn)
        .join(Conversation)
        .where(ConversationTurn.id == turn_id, Conversation.owner_id == actor_id)
        .with_for_update(of=ConversationTurn)
    )
    if turn is None:
        raise NotFoundError("会话不存在")
    if (
        turn.status != "running"
        or turn.lease_until is None
        or turn.lease_until <= datetime.now(UTC)
    ):
        raise ConflictError("此轮问答已结束或过期")
    return turn


def validate_turn(engine: Engine, actor_id: UUID, turn_id: UUID) -> None:
    """心跳只给仍属于本人、尚未过期的轮次续租。"""
    with Session(engine) as session, session.begin():
        _actor(session, actor_id)
        turn = _running(session, actor_id, turn_id)
        _validate_scope(session, turn.scope)
        now = datetime.now(UTC)
        if turn.lease_until and turn.lease_until - now < _LEASE / 2:
            turn.lease_until = now + _LEASE


def finish_turn(
    engine: Engine,
    actor_id: UUID,
    turn_id: UUID,
    retrieval_question: str,
    status: str,
    answer: str,
    citations: list[dict[str, object]],
    target_context: dict[str, object] | None = None,
    *,
    source_dependencies: Sequence[tuple[UUID, UUID]] = (),
) -> None:
    """仅拥有本轮占用者能落终态；失败和取消不保留部分答案或来源。"""
    interrupted = status in ("failed", "cancelled")
    with Session(engine) as session, session.begin():
        if not interrupted:
            _actor(session, actor_id)
        turn = _running(session, actor_id, turn_id)
        turn.status, turn.lease_until = status, None
        if interrupted:
            return
        _validate_scope(session, turn.scope)
        turn.retrieval_question = retrieval_question
        turn.answer = answer
        turn.citations = json.loads(json.dumps(citations, default=str))
        turn.source_dependencies = [
            SourceDependency(document_id=document, generation_id=generation).model_dump(
                mode="json"
            )
            for document, generation in dict.fromkeys(source_dependencies)
        ]
        if target_context is not None:
            turn.target_context = QuestionContext.model_validate(
                target_context
            ).model_dump(mode="json")
        if _hidden_turns(session, [turn]):
            raise NotFoundError("回答来源已不可用")
