"""所有模型入口共用日预留账本；沿用DeepUsage存储，不迁移或清零旧消耗。"""

from datetime import UTC, datetime
from threading import Event
from uuid import UUID

from sqlalchemy import Engine
from sqlalchemy.dialects.postgresql import insert

from zhiju.db.models import DeepUsage
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded
from zhiju.settings import Settings


class DeepBudget:
    """每题串行调用；并发请求的日上限由同一 PostgreSQL 行约束。"""

    def __init__(
        self,
        engine: Engine,
        actor_id: UUID,
        settings: Settings,
        cancelled: Event,
        *,
        deep: bool = True,
    ) -> None:
        self.engine = engine
        self.actor_id = actor_id
        self.settings = settings
        self.cancelled = cancelled
        self.request_limit = settings.model_request_token_budget
        self.daily_limit = settings.model_daily_token_budget
        if deep:
            self.request_limit = min(
                self.request_limit, settings.deep_request_token_budget
            )
            self.daily_limit = min(self.daily_limit, settings.deep_daily_token_budget)
        self.reserved: dict[str, int] = {}

    def reserve(self, component: str, amount: int) -> None:
        """在外部调用前保守扣额；取消、超时或供应商用量未知时不返还。"""
        if self.cancelled.is_set():
            raise InterruptedError("模型任务已停止")
        if amount < 1:
            raise ValueError("预留量必须为正")
        if sum(self.reserved.values()) + amount > self.request_limit:
            raise DeepBudgetExceeded("request_budget")
        daily_limit = self.daily_limit
        if amount > daily_limit:
            raise DeepBudgetExceeded("daily_budget")
        statement = (
            insert(DeepUsage)
            .values(
                actor_id=self.actor_id,
                day=datetime.now(UTC).date(),
                reserved_tokens=amount,
            )
            .on_conflict_do_update(
                index_elements=[DeepUsage.actor_id, DeepUsage.day],
                set_={"reserved_tokens": DeepUsage.reserved_tokens + amount},
                where=DeepUsage.reserved_tokens <= daily_limit - amount,
            )
            .returning(DeepUsage.reserved_tokens)
        )
        with self.engine.begin() as connection:
            if connection.scalar(statement) is None:
                raise DeepBudgetExceeded("daily_budget")
        self.reserved[component] = self.reserved.get(component, 0) + amount
        if self.cancelled.is_set():
            raise InterruptedError("模型任务已停止")
