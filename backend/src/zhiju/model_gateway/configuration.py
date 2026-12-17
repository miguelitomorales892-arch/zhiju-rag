"""版本化运行参数；服务地址和密钥始终只来自部署环境。"""

import hashlib
import json
from datetime import UTC, datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from zhiju.auth.service import require_admin
from zhiju.core.errors import ConflictError, NotFoundError
from zhiju.db.audit import record_admin_action
from zhiju.db.models import ModelConfigRevision
from zhiju.settings import Settings


class ModelOptions(BaseModel):
    """显式白名单避免未来Settings中的密钥意外进入持久化和响应。"""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    llm_model: str = Field(default="", max_length=150, pattern=r"^[\w./:-]*$")
    embedding_model: str = Field(default="", max_length=150, pattern=r"^[\w./:-]*$")
    rerank_model: str = Field(default="", max_length=150, pattern=r"^[\w./:-]*$")
    embedding_dimensions: int | None = Field(default=1024, ge=1, le=4096)
    llm_timeout_seconds: float = Field(default=60, gt=0, le=300)
    embedding_timeout_seconds: float = Field(default=30, gt=0, le=120)
    rerank_timeout_seconds: float = Field(default=5, gt=0, le=30)
    llm_max_output_tokens: int = Field(default=1024, ge=128, le=8192)
    context_max_tokens: int = Field(default=4096, ge=128, le=16384)
    context_window_tokens: int = Field(default=16384, ge=2048, le=131072)
    rerank_enabled: bool = False
    context_expand_enabled: bool = False
    rerank_candidate_count: int = Field(default=20, ge=5, le=50)

    @model_validator(mode="after")
    def validate_budget(self) -> Self:
        """预留输出及协议空间，拒绝互相矛盾的窗口预算。"""
        if (
            self.context_max_tokens + self.llm_max_output_tokens + 256
            >= self.context_window_tokens
        ):
            raise ValueError("证据、输出及协议预算必须小于上下文窗口")
        return self

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls.model_validate(
            {name: getattr(settings, name) for name in cls.model_fields}
        )


def apply_options(base: Settings, options: ModelOptions) -> Settings:
    """重新验证完整配置，保持环境凭据和各运行目录不变。"""
    validated = ModelOptions.model_validate(options.model_dump())
    return Settings.model_validate({**base.model_dump(), **validated.model_dump()})


def config_version(settings: Settings) -> str:
    """密钥轮换不改变版本；端点和允许参数进入指纹但不回显端点。"""
    values = ModelOptions.from_settings(settings).model_dump()
    values.update(
        {
            name: getattr(settings, name)
            for name in (
                "llm_base_url",
                "llm_reasoning_effort",
                "target_guard_enabled",
                "embedding_base_url",
                "rerank_base_url",
                "deep_request_token_budget",
                "deep_daily_token_budget",
                "model_request_token_budget",
                "model_daily_token_budget",
                "retrieval_mode",
            )
        }
    )
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:24]


def get_effective_settings(engine: Engine, base: Settings) -> Settings:
    """每请求读取一次，调用期间保持快照；不缓存跨进程配置。"""
    with Session(engine) as session:
        current = session.scalar(
            select(ModelConfigRevision).order_by(ModelConfigRevision.id.desc()).limit(1)
        )
        return (
            apply_options(base, ModelOptions.model_validate(current.options))
            if current
            else base
        )


def save_configuration(
    engine: Engine,
    base: Settings,
    actor_id: UUID,
    expected_version: str,
    options: ModelOptions | None = None,
    restore_id: int | None = None,
) -> Settings:
    """串行化版本追加，回退同样产生新修订；不触发重建或外部计费。"""
    with Session(engine) as session, session.begin():
        require_admin(session, actor_id)
        session.execute(text("SELECT pg_advisory_xact_lock(7411051401)"))
        current = session.scalar(
            select(ModelConfigRevision).order_by(ModelConfigRevision.id.desc()).limit(1)
        )
        effective = (
            apply_options(base, ModelOptions.model_validate(current.options))
            if current
            else base
        )
        if config_version(effective) != expected_version:
            raise ConflictError("配置已改变，请刷新后再保存")
        if restore_id is not None:
            previous = session.get(ModelConfigRevision, restore_id)
            if previous is None:
                raise NotFoundError("配置修订不存在")
            options = ModelOptions.model_validate(previous.options)
        if options is None:
            raise ConflictError("缺少配置参数")
        result = apply_options(base, options)
        # 第一项保留环境基线，确保首次编辑也有可回退目标。
        if current is None:
            session.add(
                ModelConfigRevision(
                    options=ModelOptions.from_settings(base).model_dump(),
                    created_by=actor_id,
                )
            )
            session.flush()
        revision = ModelConfigRevision(
            options=options.model_dump(),
            created_by=actor_id,
            created_at=datetime.now(UTC),
        )
        session.add(revision)
        session.flush()
        record_admin_action(
            session,
            actor_id,
            "保存模型配置"
            if restore_id is None
            else f"恢复模型配置至版本 {restore_id}",
            "配置修订",
            revision.id,
        )
        return result
