"""问答事件与来源契约，不依赖 HTTP。"""

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from zhiju.chat.followups import ReferenceStatus
from zhiju.knowledge_base.retrieval_types import SearchOptions

type ChatTask = Literal["qa", "compare", "summary"]


@dataclass
class Termination:
    """运行器在取消之前写明原因，观测层收尾时读取同一任务状态。"""

    reason: str | None = None


current_termination: ContextVar[Termination | None] = ContextVar(
    "chat_termination", default=None
)


@dataclass(frozen=True)
class ChatRequest:
    question: str
    knowledge_base_ids: list[UUID]
    options: SearchOptions | None = None
    conversation_id: UUID | None = None
    task: ChatTask = "qa"
    generation_ids: list[UUID] = field(default_factory=list)
    # 以下字段只在服务端完成所有权检查后填充。
    retrieval_question: str | None = None
    memories: tuple[str, ...] = ()
    turn_id: UUID | None = None
    deep_search: bool = False
    request_id: UUID | None = None
    selected_target: str | None = None
    target_attribute: str | None = None
    clarification_sources: tuple[tuple[UUID, UUID], ...] = ()
    reference_status: ReferenceStatus | None = None
    reference_history: tuple[str, ...] = ()


@dataclass(frozen=True)
class Citation:
    id: str
    chunk_id: UUID
    document_id: UUID
    generation_id: UUID
    upload_id: UUID
    knowledge_base_id: UUID
    filename: str
    text: str
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    title_path: list[str]
    product_version: str | None = None


@dataclass(frozen=True)
class ChatEvent:
    event: str
    data: dict[str, object]
