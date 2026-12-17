"""管理员配置与运行入口；读写权限和正文隐私与普通业务保持一致。"""

import asyncio
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from zhiju.api.dependencies import AdminUser, AppSettings, CurrentUser, Database
from zhiju.auth.service import require_admin
from zhiju.core.errors import NotFoundError, RateLimitError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import (
    AdminAudit,
    AnswerFeedback,
    ExecutionTrace,
    ModelConfigRevision,
    User,
)
from zhiju.knowledge_base import operations
from zhiju.model_gateway.chat import ChatModelClient, ChatModelError
from zhiju.model_gateway.configuration import (
    ModelOptions,
    apply_options,
    config_version,
    get_effective_settings,
    save_configuration,
)
from zhiju.model_gateway.embeddings import EmbeddingClient, EmbeddingError
from zhiju.model_gateway.rerank import RerankClient, RerankError
from zhiju.settings import Settings

router = APIRouter(prefix="/operations", tags=["运行管理"])
_probe_slots = asyncio.Semaphore(2)


@router.get("/readiness")
def readiness(admin: AdminUser, engine: Database, base: AppSettings) -> dict[str, str]:
    """仅管理员探测存储依赖，不自动调用计费模型。"""
    from zhiju.core.readiness import check_dependencies

    return check_dependencies(engine, base)


class ConfigChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: str = Field(min_length=1, max_length=64)
    options: ModelOptions


class RestoreConfig(BaseModel):
    expected_version: str = Field(min_length=1, max_length=64)


class ProbeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    component: Literal["llm", "embedding", "rerank"]
    options: ModelOptions


class FeedbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trace_id: UUID
    category: Literal["missing", "answer", "citation", "version", "other"]
    comment: str = Field(default="", max_length=1000)


class FeedbackStatus(BaseModel):
    status: Literal["pending", "reviewed", "resolved"]


class FeedbackView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    trace_id: UUID
    category: str
    comment: str
    status: str
    created_at: datetime


class AuditView(BaseModel):
    id: int
    created_at: datetime
    actor_name: str
    action: str
    target_type: str
    target_id: str
    target_name: str | None


@router.get("/audit")
def list_audit(admin: AdminUser, engine: Database) -> list[AuditView]:
    """管理员可查看最近 50 条管理变更。账号停用后仍可追溯。"""
    with Session(engine) as session:
        require_admin(session, admin.id)
        rows = session.execute(
            select(AdminAudit, User.username)
            .outerjoin(User, User.id == AdminAudit.actor_id)
            .order_by(AdminAudit.id.desc())
            .limit(50)
        )
        return [
            AuditView(
                id=row.id,
                created_at=row.created_at,
                actor_name=username or str(row.actor_id),
                action=row.action,
                target_type=row.target_type,
                target_id=row.target_id,
                target_name=row.target_name,
            )
            for row, username in rows
        ]


def configuration_view(engine: Database, base: Settings) -> dict[str, object]:
    """只公开白名单参数、服务主机及最近配置修订。"""
    effective = get_effective_settings(engine, base)
    with Session(engine) as session:
        history = [
            {
                "id": row.id,
                "created_at": row.created_at.isoformat(),
                "options": row.options,
            }
            for row in session.scalars(
                select(ModelConfigRevision)
                .order_by(ModelConfigRevision.id.desc())
                .limit(50)
            )
        ]
    return {
        "version": config_version(effective),
        "options": ModelOptions.from_settings(effective).model_dump(),
        "history": history,
        "services": {
            component: {
                "host": urlsplit(str(getattr(base, component + "_base_url"))).hostname,
                "configured": bool(
                    getattr(base, component + "_api_key").get_secret_value()
                ),
            }
            for component in ("llm", "embedding", "rerank")
        },
        "limits": {
            "parallel_answers": base.chat_max_concurrent,
            "per_account": 1,
            "retries": 0,
            "embedding_batch": 10,
            "embedding_characters": 4096,
            "deep_total_seconds": 60,
        },
    }


@router.get("/models")
def read_models(
    admin: AdminUser, engine: Database, base: AppSettings
) -> dict[str, object]:
    """读取当前模型参数，凭据仅返回是否配置。"""
    return configuration_view(engine, base)


@router.post("/models")
def change_models(
    body: ConfigChange, admin: AdminUser, engine: Database, base: AppSettings
) -> dict[str, object]:
    """校验并追加默认配置，旧版本冲突由业务层拒绝。"""
    save_configuration(engine, base, admin.id, body.expected_version, body.options)
    return configuration_view(engine, base)


@router.post("/models/{revision_id}/restore")
def restore_models(
    revision_id: int,
    body: RestoreConfig,
    admin: AdminUser,
    engine: Database,
    base: AppSettings,
) -> dict[str, object]:
    """复制历史参数为新修订，不改动索引。"""
    save_configuration(
        engine, base, admin.id, body.expected_version, restore_id=revision_id
    )
    return configuration_view(engine, base)


def _test_sync(settings: Settings, component: str) -> None:
    if component == "embedding":
        with EmbeddingClient(settings) as client:
            client.embed_query("ZhiJu connection test")
    else:
        with RerankClient(settings) as reranker:
            reranker.rerank("ZhiJu", ["ZhiJu connection test"])


@router.post("/models/test")
async def test_models(
    body: ProbeConfig, admin: AdminUser, engine: Database, base: AppSettings
) -> dict[str, object]:
    """显式操作只发送固定公开句子，不使用用户资料，失败不重试。"""
    if _probe_slots.locked():
        raise RateLimitError("连接测试正在进行，请稍后重试")
    settings = apply_options(base, body.options)
    from threading import Event

    from zhiju.chat.budget import DeepBudget

    # 固定探测输入加协议/最大输出的保守预留，与其他入口共用日账本。
    budget = DeepBudget(engine, admin.id, settings, Event(), deep=False)
    await run_in_threadpool(
        budget.reserve,
        "probe",
        256 + (settings.llm_max_output_tokens if body.component == "llm" else 64),
    )
    try:
        async with _probe_slots:
            if body.component == "llm":
                probe = settings.model_copy(update={"llm_reasoning_effort": "off"})
                async with ChatModelClient(probe) as client:
                    async for _ in client.stream(
                        [HumanMessage(content="Reply with OK. Connection test.")]
                    ):
                        pass
            else:
                from zhiju.chat.service import complete_thread

                await complete_thread(
                    lambda: _test_sync(settings, body.component), Event()
                )
    except (ChatModelError, EmbeddingError, RerankError) as error:
        raise HTTPException(
            422,
            "连接或能力测试失败：" + str(error) + "。未自动重试。",
        ) from None

    def authorize() -> None:
        with Session(engine) as session:
            require_admin(session, admin.id)

    await run_in_threadpool(authorize)
    return {
        "status": "ok",
        "component": body.component,
        "cost": "unknown",
        "version": config_version(settings),
    }


@router.get("/traces")
def list_traces(
    user: CurrentUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    turn_id: UUID | None = None,
) -> list[dict[str, object]]:
    """分页读取本人或管理员可见的非敏感执行摘要。"""
    with Session(engine) as session:
        query = select(ExecutionTrace).where(
            ExecutionTrace.created_at >= operations.cutoff()
        )
        if not user.is_admin:
            query = query.where(ExecutionTrace.owner_id == user.id)
        if turn_id:
            query = query.where(ExecutionTrace.turn_id == turn_id)
        return [
            {
                "id": str(row.id),
                "created_at": row.created_at.isoformat(),
                "details": row.details,
            }
            for row in session.scalars(
                query.order_by(ExecutionTrace.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        ]


@router.get("/traces/{trace_id}")
def read_trace(
    trace_id: UUID, user: CurrentUser, engine: Database
) -> dict[str, object]:
    """按服务端请求ID授权读取，过期记录不再可见。"""
    with Session(engine) as session:
        row = operations.visible_trace(session, user.id, trace_id)
        return {
            "id": str(row.id),
            "details": row.details,
            "created_at": row.created_at.isoformat(),
        }


@router.post("/feedback")
def give_feedback(
    body: FeedbackBody, user: CurrentUser, engine: Database
) -> FeedbackView:
    """只允许给本人的执行记录提交或更新意见。"""
    return FeedbackView.model_validate(
        operations.submit_feedback(
            engine, user.id, body.trace_id, body.category, body.comment.strip()
        )
    )


@router.get("/feedback")
def feedback_queue(
    admin: AdminUser,
    engine: Database,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[dict[str, object]]:
    """管理员队列只包含显式意见与关联统计，不返回会话正文。"""
    with Session(engine) as session:
        rows = session.execute(
            select(AnswerFeedback, ExecutionTrace)
            .join(ExecutionTrace)
            .where(ExecutionTrace.created_at >= operations.cutoff())
            .order_by(AnswerFeedback.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        return [
            {
                **FeedbackView.model_validate(feedback).model_dump(mode="json"),
                "details": trace.details,
            }
            for feedback, trace in rows
        ]


@router.patch("/feedback/{feedback_id}")
def review_feedback(
    feedback_id: UUID, body: FeedbackStatus, admin: AdminUser, engine: Database
) -> FeedbackView:
    """在写事务内复查管理员身份并更新人工处理状态。"""
    with Session(engine, expire_on_commit=False) as session, session.begin():
        require_admin(session, admin.id)
        row = session.scalar(
            select(AnswerFeedback)
            .join(ExecutionTrace)
            .where(
                AnswerFeedback.id == feedback_id,
                ExecutionTrace.created_at >= operations.cutoff(),
            )
            .with_for_update(of=AnswerFeedback)
        )
        if row is None:
            raise NotFoundError("反馈不存在或已过期")
        if row.status != body.status:
            status = {"pending": "待处理", "reviewed": "已核对", "resolved": "已解决"}
            record_admin_action(
                session, admin.id, "标为" + status[body.status], "反馈", row.id
            )
            row.status = body.status
        return FeedbackView.model_validate(row)


@router.get("/summary")
def read_summary(admin: AdminUser, engine: Database) -> dict[str, object]:
    """汇总任务及近30天问答状态，保持未知费用语义。"""
    return operations.summary(engine, admin.id)


@router.delete("/history")
def clear_expired(admin: AdminUser, engine: Database) -> dict[str, int]:
    """仅删除到期诊断及级联反馈，保留业务资料。"""
    return {"deleted": operations.cleanup_history(engine, admin.id)}
