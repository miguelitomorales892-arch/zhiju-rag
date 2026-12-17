"""从已授权片段生成本轮引用；模型不能自行构造来源地址。"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from zhiju.chat.types import Citation
from zhiju.knowledge_base.retrieval import SearchHit

CITATION_PATTERN = re.compile(r"\[(E\d+)\]")
_MODEL_LABEL = re.compile(r"【(E[0-9]+)】|［(E[0-9]+)］|\{\{(E[0-9]+)\}\}")


def normalize_model_labels(text: str) -> str:
    """只统一模型显式编号的外框，不对原始证据或逐文档摘录做替换。"""
    return _MODEL_LABEL.sub(r"[\1\2\3]", text)


@dataclass(frozen=True)
class CitationValidation:
    valid_ids: list[str]
    invalid_ids: list[str]


def make_citations(hits: Sequence[SearchHit]) -> list[Citation]:
    """最多5段、6000字符，保留原文区间；不将字符预算冒充 token 数。"""
    remaining = 6000
    seen: set[UUID] = set()
    result: list[Citation] = []
    for hit in hits:
        if hit.chunk_id in seen or not hit.text.strip():
            continue
        if remaining <= 0 or len(result) == 5:
            break
        seen.add(hit.chunk_id)
        text = hit.text[:remaining]
        remaining -= len(text)
        # 分隔符属于其前一行；末尾换行不凭空增加一行正文。
        line_count = len(re.split(r"\r\n|\r|\n", text)) - int(
            text.endswith(("\n", "\r"))
        )
        result.append(
            Citation(
                id=f"E{len(result) + 1}",
                chunk_id=hit.chunk_id,
                document_id=hit.document_id,
                generation_id=hit.generation_id,
                upload_id=hit.upload_id,
                knowledge_base_id=hit.knowledge_base_id,
                filename=hit.filename,
                text=text,
                start_offset=hit.start_offset,
                end_offset=hit.start_offset + len(text),
                start_line=hit.start_line,
                end_line=hit.start_line + max(0, line_count - 1),
                title_path=hit.title_path,
                product_version=hit.product_version,
            )
        )
    return result


def source_labels(sources: object) -> list[str]:
    """将模型明确选用的来源转成正文标签，授权归属仍由正文引用校验判定。"""
    if sources is None:
        return []
    if isinstance(sources, str):
        sources = re.split("[,，、]", sources)
    if not isinstance(sources, list):
        raise ValueError("来源应为编号列表")
    labels: list[str] = []
    for item in sources:
        if not isinstance(item, str):
            raise ValueError("来源编号应为字符串")
        label = normalize_model_labels(item.strip())
        if re.fullmatch(r"E[0-9]+", label):
            label = f"[{label}]"
        elif not CITATION_PATTERN.fullmatch(label):
            raise ValueError("来源编号无效")
        if label not in labels:
            labels.append(label)
    return labels


def validate_citations(
    answer: str, citations: Sequence[Citation]
) -> CitationValidation:
    """仅验证引用归属，不声称检验了证据对结论的语义支持。"""
    allowed = {item.id for item in citations}
    cited = list(dict.fromkeys(CITATION_PATTERN.findall(answer)))
    return CitationValidation(
        [key for key in cited if key in allowed],
        [key for key in cited if key not in allowed],
    )
