"""有界澄清状态与确定性选择；不会将模型候选当作系统指令。"""

import re
from collections.abc import Sequence
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from zhiju.chat.followups import is_correction, is_topic_switch

type Label = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=160,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]


def _validate_option_sources(options: Sequence[str], sources: Sequence[str]) -> None:
    if any(not any(option in source for source in sources) for option in options):
        raise ValueError("澄清候选不在本轮提供的来源中")


class Clarification(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    attribute: Label
    options: list[Label] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def distinct_options(self) -> Self:
        if len({label.casefold() for label in self.options}) != len(self.options):
            raise ValueError("澄清候选必须不同")
        return self

    def validate_sources(self, sources: Sequence[str]) -> None:
        """逐字来源校验仅限制候选来源，不宣称证明问题存在语义歧义。"""
        _validate_option_sources(self.options, sources)


class IncompleteClarification(BaseModel):
    """仅识别0/1项的可恢复元数据；不是可选择或可保存的目标候选。"""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    attribute: Label
    options: list[Label] = Field(max_length=1)

    def validate_sources(self, sources: Sequence[str]) -> None:
        """即使不会展示唯一标签，也不能忽略其来源校验。"""
        _validate_option_sources(self.options, sources)


class SourceDependency(BaseModel):
    """解释历史指代时依赖的授权来源，不是本轮事实引用。"""

    model_config = ConfigDict(extra="forbid", frozen=True)
    document_id: UUID
    generation_id: UUID


class QuestionContext(Clarification):
    question: str = Field(min_length=1, max_length=4096)
    selected: Label | None = None
    source_dependencies: list[SourceDependency] = Field(default_factory=list)

    @model_validator(mode="after")
    def selected_is_option(self) -> Self:
        if self.selected is not None and self.selected not in self.options:
            raise ValueError("选择不属于本轮候选")
        return self

    def query(self) -> str:
        """保留原限制条件；确认对象独立标记，不把短答作为新的检索任务。"""
        query = f"{self.question}\n用户确认对象：{self.selected}\n所问属性：{self.attribute}"
        # Embedding 查询上限为4096字符。长原问不截断限制条件，选择仍经
        # ChatRequest.selected_target 独立传递到回答，不依赖检索串携带。
        return query if len(query) <= 4096 else self.question

    def notice(self) -> str:
        choices = "\n".join(f"{i}. {label}" for i, label in enumerate(self.options, 1))
        return f"你想查询哪个对象的“{self.attribute}”？\n{choices}\n请回复编号或对象名称；也可以直接提出新的完整问题。"


def resolve_selection(reply: str, pending: QuestionContext) -> QuestionContext | None:
    """无歧义短答选候选；未选中则原样重问，完整新问题结束旧澄清。"""
    text = reply.strip().rstrip("。.!！")
    if is_topic_switch(text) or is_correction(text):
        return None
    text = re.sub(r"^(?:我选(?:择)?|选择|我问的是|我要问的是)\s*", "", text).strip()
    ordinal = {"前者": 0, "后者": 1, "first": 0, "latter": 1}
    index = ordinal.get(text.casefold()) if len(pending.options) == 2 else None
    if match := re.fullmatch(r"第?([1-4一二三四])(?:个|项)?", text):
        index = (
            "一二三四".index(match[1]) if match[1] in "一二三四" else int(match[1]) - 1
        )
    if index is not None and 0 <= index < len(pending.options):
        return pending.model_copy(update={"selected": pending.options[index]})
    matches = [
        name
        for name in pending.options
        if text.casefold() == name.casefold()
        or name.casefold().endswith(" " + text.casefold())
    ]
    if len(matches) == 1:
        return pending.model_copy(update={"selected": matches[0]})
    if (
        text.startswith(("换个话题", "另一个问题", "另外一个问题"))
        or "?" in text
        or "？" in text
        or len(text) > 160
        or re.search(
            r"是什么|是多少|如何|怎么|为什么|有哪些|是否|^(?:请|解释|介绍|说明|总结|查询|查一下)|^(?:explain|describe|summari[sz]e|what|how|why|which|when|where)\b",
            text,
            re.I,
        )
    ):
        return None
    return pending
