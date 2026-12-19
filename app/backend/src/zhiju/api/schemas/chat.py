"""单轮问答只接受问题与库范围，拒绝客户端注入模型配置或证据。"""

from typing import Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from zhiju.chat.types import ChatTask
from zhiju.knowledge_base.retrieval_types import SearchOptions


class ChatRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=4096)
    knowledge_base_ids: list[UUID] = Field(min_length=1, max_length=100)
    options: SearchOptions = Field(default_factory=SearchOptions)
    conversation_id: UUID | None = None
    task: ChatTask = "qa"
    deep_search: StrictBool = False
    generation_ids: list[UUID] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def check_selected_scope(self) -> Self:
        """普通检索沿用筛选选项，范围任务只接受逐个明确选定的不可变代次。"""
        if self.deep_search and self.task != "qa":
            raise ValueError("深入检索仅适用于问答模式")
        count = len(self.generation_ids)
        if len(set(self.generation_ids)) != count:
            raise ValueError("请选择不同的文档版本")
        if self.task == "qa" and count:
            raise ValueError("普通问答不接受比较用的文档代次")
        if (self.task == "compare" and count < 2) or (
            self.task == "summary" and not count
        ):
            raise ValueError("比较至少选择两份资料，摘要至少选择一份")
        return self

    @field_validator("question")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("问题不能为空")
        return value
