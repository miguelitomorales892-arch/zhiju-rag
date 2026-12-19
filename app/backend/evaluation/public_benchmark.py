"""公开人工标签的辅助指标与AI复核校验，不将自动输出改标为人工评分。"""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def normalize_answer(text: str) -> str:
    """去引用、空白和句末标点；保留否定词、数值符号与小数点。"""
    text = re.sub(r"\[E\d+\]", "", text)
    text = unicodedata.normalize("NFKC", text).casefold()
    text = re.sub(r"(?<!\d)\.|\.(?!\d)", "", text)
    return "".join(
        char
        for char in text
        if not char.isspace() and char not in '。!?，,;；:："“”‘’「」『』《》'
    )


def reference_metrics(answer: str, references: Sequence[str]) -> dict[str, float]:
    """全回答归一化EM与字符袋F1；不是官方CMRC分词F1或语义正确率。"""
    golds = [normalize_answer(item) for item in references]
    if not golds or any(not item for item in golds):
        raise ValueError("参考答案必须非空")
    predicted = normalize_answer(answer)
    best = 0.0
    for gold in golds:
        common = sum((Counter(predicted) & Counter(gold)).values())
        best = max(best, 2 * common / (len(predicted) + len(gold)))
    return {
        "exact_match": float(predicted in golds),
        "character_f1": best,
        "reference_present": float(any(gold in predicted for gold in golds)),
    }


def binary_agreement(
    golds: Sequence[bool], predictions: Sequence[bool | None]
) -> dict[str, Any]:
    """人工标签对比；缺失留在准确率分母，置信区间为Wilson 95%。"""
    if len(golds) != len(predictions) or not golds:
        raise ValueError("标签和预测需要同长度非空样本")
    if any(type(value) is not bool for value in golds) or any(
        value is not None and type(value) is not bool for value in predictions
    ):
        raise ValueError("标签必须为布尔值，预测可以未知")
    pairs = list(zip(golds, predictions, strict=True))
    correct = sum(gold == predicted for gold, predicted in pairs)
    n = len(pairs)
    rate = correct / n
    z = 1.959963984540054
    divisor = 1 + z * z / n
    center = (rate + z * z / (2 * n)) / divisor
    margin = z * math.sqrt(rate * (1 - rate) / n + z * z / (4 * n * n)) / divisor
    true_positive = sum(gold and predicted is True for gold, predicted in pairs)
    true_negative = sum(not gold and predicted is False for gold, predicted in pairs)
    positives = sum(golds)
    negatives = n - positives
    return {
        "samples": n,
        "accuracy": rate,
        "accuracy_ci95": [max(0.0, center - margin), min(1.0, center + margin)],
        "true_positive": true_positive,
        "true_negative": true_negative,
        "false_positive": sum(
            not gold and predicted is True for gold, predicted in pairs
        ),
        "false_negative": sum(gold and predicted is False for gold, predicted in pairs),
        "missing": sum(predicted is None for predicted in predictions),
        "balanced_accuracy": (
            (true_positive / positives + true_negative / negatives) / 2
            if positives and negatives
            else None
        ),
    }


class Quote(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source_id: str
    text: str = Field(min_length=1)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    text: str = Field(min_length=1)
    cited_ids: list[str]
    supported: bool
    quotes: list[Quote]


class AnswerReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    correct: bool
    refused: bool
    reason: str = Field(min_length=1)
    claims: list[Claim]


def validate_review(
    data: Mapping[str, Any], answer: str, sources: Mapping[str, str]
) -> dict[str, Any]:
    """约束复核证据可回查；字面校验不能证明模型的语义判断一定正确。"""
    review = AnswerReview.model_validate(data)
    for claim in review.claims:
        if claim.text not in answer:
            raise ValueError("事实摘录必须来自实际回答")
        if len(claim.cited_ids) != len(set(claim.cited_ids)):
            raise ValueError("事实引用不能重复")
        if any(source_id not in sources for source_id in claim.cited_ids):
            raise ValueError("事实引用必须属于本题实际来源")
        if any(f"[{source_id}]" not in answer for source_id in claim.cited_ids):
            raise ValueError("复核不能为回答补造引用")
        if claim.cited_ids:
            positions = [
                match.end() for match in re.finditer(re.escape(claim.text), answer)
            ]
            if len(positions) != 1:
                raise ValueError("当前事实的位置不唯一，引用绑定未知")
            # 评分器有时把末尾引用一起摘录。仅移动绑定起点，不补造引用；
            # 含多个事实及中间引用的摘录仍拒绝，避免跨事实合并证据。
            end = positions[0]
            suffix = re.search(r"(?:\[E\d+\]\s*)+[。.!！?？,，;；:：\s]*$", claim.text)
            if suffix:
                if re.search(r"\[E\d+\]", claim.text[: suffix.start()]):
                    raise ValueError("引用必须绑定当前事实，不能合并中间引用")
                end -= len(claim.text) - suffix.start()
            trailing = re.match(
                r"^[\s。.!！?？,，;；:：]*((?:\[E\d+\]\s*)+)", answer[end:]
            )
            local_ids = (
                set(re.findall(r"\[(E\d+)\]", trailing.group(1))) if trailing else set()
            )
            if set(claim.cited_ids) != local_ids:
                raise ValueError("引用必须紧随当前事实，不能借用其他句子的引用")
        if claim.supported and (not claim.cited_ids or not claim.quotes):
            raise ValueError("支持判定必须有实际引用及可回查原文")
        for quote in claim.quotes:
            if quote.source_id not in claim.cited_ids or quote.text not in sources.get(
                quote.source_id, ""
            ):
                raise ValueError("支持摘录必须位于所引来源原文中")
    return {
        "review_status": "ai_assisted",
        "correct": review.correct,
        "refused": review.refused,
        "reason": review.reason,
        "evidence_claims": len(review.claims),
        "cited_claims": sum(bool(claim.cited_ids) for claim in review.claims),
        "supported_claims": sum(claim.supported for claim in review.claims),
        "claims": [claim.model_dump() for claim in review.claims],
    }
