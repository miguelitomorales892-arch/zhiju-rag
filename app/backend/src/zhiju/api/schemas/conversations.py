"""私有数据 API 只接受本人可编辑字段，账号和来源字段由服务端赋值。"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
)

from zhiju.chat.memory_policy import clean_memory


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


type Title = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


class ConversationCreate(_Body):
    title: Title = "新会话"


class ConversationRename(_Body):
    title: Title


class ConversationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    scope: dict[str, object]
    updated_at: datetime


class TurnView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    question: str
    retrieval_question: str
    scope: dict[str, object]
    status: str
    answer: str
    citations: list[dict[str, object]]
    created_at: datetime


class ConversationDetail(ConversationView):
    turns: list[TurnView]


class MemoryWrite(_Body):
    content: Annotated[str, Field(max_length=240), AfterValidator(clean_memory)]


class MemorySetting(_Body):
    auto_enabled: StrictBool


class MemoryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    content: str
    source: Literal["explicit", "auto"]
    updated_at: datetime


class MemoryList(MemorySetting):
    items: list[MemoryView]
