"""运行摘要与反馈事务；管理者只能看到无正文的统计和显式提交的意见。"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Engine, delete, func, select
from sqlalchemy.orm import Session

from zhiju.auth.service import require_admin
from zhiju.core.errors import ForbiddenError, NotFoundError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import (
    AnswerFeedback,
    DocumentUpload,
    ExecutionTrace,
    IndexGeneration,
    User,
)


def cutoff() -> datetime:
    """计算诊断记录可见性和清理使用的同一30天边界。"""
    return datetime.now(UTC) - timedelta(days=30)


def visible_trace(
    session: Session, actor_id: UUID, trace_id: UUID, *, owner_only: bool = False
) -> ExecutionTrace:
    """反馈写事务复查账号及所有权，管理员也不能冒用他人的trace提交。"""
    actor = session.scalar(
        select(User).where(User.id == actor_id).with_for_update(read=True)
    )
    if actor is None or not actor.is_active:
        raise ForbiddenError("账号不可用")
    row = session.get(ExecutionTrace, trace_id, with_for_update=True)
    if (
        row is None
        or row.created_at < cutoff()
        or (row.owner_id != actor_id and (owner_only or not actor.is_admin))
    ):
        raise NotFoundError("执行记录不存在或已过期")
    return row


def submit_feedback(
    engine: Engine, actor_id: UUID, trace_id: UUID, category: str, comment: str
) -> AnswerFeedback:
    """按trace行锁串行化重复提交，更新后回到待处理状态。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        visible_trace(session, actor_id, trace_id, owner_only=True)
        row = session.scalar(
            select(AnswerFeedback).where(AnswerFeedback.trace_id == trace_id)
        )
        if row is None:
            row = AnswerFeedback(trace_id=trace_id, category=category, comment=comment)
            session.add(row)
        else:
            row.category, row.comment, row.status = category, comment, "pending"
        session.flush()
        return row


def cleanup_history(engine: Engine, actor_id: UUID) -> int:
    """仅清理到期的诊断与级联反馈，保留原文、索引和私人会话。"""
    with Session(engine) as session, session.begin():
        require_admin(session, actor_id)
        rows = session.scalars(
            delete(ExecutionTrace)
            .where(ExecutionTrace.created_at < cutoff())
            .returning(ExecutionTrace.id)
        ).all()
        if rows:
            record_admin_action(
                session, actor_id, "清理过期执行记录", "删除条数", len(rows)
            )
        return len(rows)


def summary(engine: Engine, actor_id: UUID) -> dict[str, object]:
    """返回任务标识、状态和无正文摘要供管理员定位问题。"""
    with Session(engine) as session, session.begin():
        require_admin(session, actor_id)
        result: dict[str, object] = {"retention_days": 30, "cost": "unknown"}
        models: tuple[tuple[str, type[DocumentUpload] | type[IndexGeneration]], ...] = (
            ("uploads", DocumentUpload),
            ("indexes", IndexGeneration),
        )
        for name, model in models:
            result[name] = [
                {
                    "id": str(row.id),
                    "status": row.status,
                    "error_code": row.error_code,
                    "execution": row.execution,
                    "created_at": row.created_at.isoformat(),
                }
                for row in session.execute(
                    select(
                        model.id,
                        model.status,
                        model.error_code,
                        model.execution,
                        model.created_at,
                    )
                    .order_by(model.created_at.desc())
                    .limit(30)
                )
            ]
            result[name + "_counts"] = dict(
                session.execute(
                    select(model.status, func.count()).group_by(model.status)
                ).all()
            )
        outcome = ExecutionTrace.details["status"].astext
        result["answers"] = dict(
            session.execute(
                select(outcome, func.count())
                .where(ExecutionTrace.created_at >= cutoff())
                .group_by(outcome)
            ).all()
        )
        return result
