"""限定代次的完整证据读取与可核验的摘录式比较，独立于 Top-K 检索。"""

import json
import re
import time
from collections import defaultdict
from collections.abc import AsyncGenerator, Sequence
from dataclasses import asdict, dataclass
from threading import Event
from typing import Literal
from uuid import UUID, uuid4

from pydantic import SecretStr
from sqlalchemy import Engine, Select, func, select
from sqlalchemy.orm import Session

from zhiju.auth.service import resolve_session
from zhiju.chat.service import complete_thread
from zhiju.chat.types import ChatEvent, Citation
from zhiju.core.errors import ConflictError, NotFoundError, UnauthenticatedError
from zhiju.db.models import Document, DocumentChunk, DocumentUpload, IndexGeneration
from zhiju.knowledge_base.retrieval import _active_actor, _lock_libraries

MAX_CHUNKS = 24
MAX_CHARS = 12_000
MAX_SOURCES = 8


@dataclass(frozen=True)
class ComparisonSource:
    """可供普通账号明确选择的一个保留代次。"""

    knowledge_base_id: UUID
    document_id: UUID
    generation_id: UUID
    filename: str
    product_version: str | None
    state: Literal["current", "historical"]
    chunk_count: int


def _sources_query(
    session: Session, actor_id: UUID, library_ids: Sequence[UUID]
) -> Select[UUID, UUID, UUID, str, str | None, bool, int]:
    _active_actor(session, actor_id)
    if not library_ids or set(_lock_libraries(session, list(library_ids))) != set(
        library_ids
    ):
        raise NotFoundError("所选知识库已不可用")
    return (
        select(
            Document.knowledge_base_id,
            Document.id,
            IndexGeneration.id,
            DocumentUpload.original_name,
            IndexGeneration.product_version,
            Document.current_generation_id == IndexGeneration.id,
            IndexGeneration.chunk_count,
        )
        .select_from(Document)
        .join(IndexGeneration, IndexGeneration.document_id == Document.id)
        .join(DocumentUpload, DocumentUpload.id == IndexGeneration.upload_id)
        .where(
            Document.knowledge_base_id.in_(library_ids),
            Document.status == "active",
            DocumentUpload.knowledge_base_id == Document.knowledge_base_id,
            DocumentUpload.status == "parsed",
            DocumentUpload.parsed_text.is_not(None),
            IndexGeneration.status.in_(("published", "retired")),
        )
    )


def _source_rows(
    session: Session, query: Select[UUID, UUID, UUID, str, str | None, bool, int]
) -> list[ComparisonSource]:
    return [
        ComparisonSource(
            lib, doc, gid, name, version, "current" if current else "historical", count
        )
        for lib, doc, gid, name, version, current, count in session.execute(query)
    ]


def list_comparison_sources(
    engine: Engine, actor_id: UUID, library_id: UUID, offset: int, limit: int
) -> list[ComparisonSource]:
    """按文档与代次稳定分页，最近建立的代次优先。"""
    with Session(engine) as session, session.begin():
        query = _sources_query(session, actor_id, [library_id]).order_by(
            Document.name,
            Document.id,
            IndexGeneration.created_at.desc(),
            IndexGeneration.id,
        )
        return _source_rows(session, query.offset(offset).limit(limit))


def _selected_sources(
    session: Session,
    actor_id: UUID,
    library_ids: Sequence[UUID],
    generation_ids: Sequence[UUID],
) -> list[ComparisonSource]:
    query = _sources_query(session, actor_id, library_ids).where(
        IndexGeneration.id.in_(generation_ids)
    )
    by_id = {item.generation_id: item for item in _source_rows(session, query)}
    if by_id.keys() != set(generation_ids):
        raise NotFoundError("所选代次已删除或超出授权范围")
    return [by_id[gid] for gid in generation_ids]


def _read_scope(
    session: Session, sources: Sequence[ComparisonSource]
) -> tuple[list[Citation], str | None]:
    """在读取正文前核对每个代次的发布清单、实际条数和字符预算。"""
    by_id = {item.generation_id: item for item in sources}
    where = DocumentChunk.generation_id.in_(by_id.keys())
    if sum(item.chunk_count for item in sources) > MAX_CHUNKS:
        return [], "所选文档内容过多，请减少所选文档或版本。"
    sizes = session.execute(
        select(
            DocumentChunk.generation_id,
            func.count(),
            func.sum(func.length(DocumentChunk.text)),
        )
        .where(where)
        .group_by(DocumentChunk.generation_id)
    ).all()
    if {gid: n for gid, n, _ in sizes} != {
        gid: item.chunk_count for gid, item in by_id.items()
    }:
        raise ConflictError("所选版本的已收录内容不完整")
    if sum(size for _, _, size in sizes) > MAX_CHARS:
        return [], f"所选范围超过 {MAX_CHARS} 个证据字符，请减少所选文档或版本。"
    chunks = session.execute(
        select(DocumentChunk, IndexGeneration.upload_id)
        .join(IndexGeneration)
        .where(where)
        .order_by(DocumentChunk.ordinal)
    )
    grouped: dict[UUID, list[tuple[DocumentChunk, UUID]]] = defaultdict(list)
    for chunk, upload_id in chunks:
        grouped[chunk.generation_id].append((chunk, upload_id))
    citations: list[Citation] = []
    for item in sources:
        if len(grouped[item.generation_id]) != item.chunk_count or not item.chunk_count:
            raise ConflictError("所选版本的完整内容不可用")
        for ordinal, (chunk, upload_id) in enumerate(grouped[item.generation_id]):
            if (
                ordinal != chunk.ordinal
                or len(chunk.text) != chunk.end_offset - chunk.start_offset
            ):
                raise ConflictError("所选版本的内容顺序或位置不完整")
            citations.append(
                Citation(
                    id=f"E{len(citations) + 1}",
                    chunk_id=chunk.id,
                    generation_id=item.generation_id,
                    document_id=item.document_id,
                    upload_id=upload_id,
                    knowledge_base_id=item.knowledge_base_id,
                    filename=item.filename,
                    text=chunk.text,
                    start_offset=chunk.start_offset,
                    end_offset=chunk.end_offset,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                    title_path=json.loads(chunk.title_path),
                    product_version=item.product_version,
                )
            )
    return citations, None


def _display(text: str) -> str:
    """原文中的引用样式不能伪装成本轮证据。"""
    return re.sub(r"\[(E\d+)\]", r"［\1］", " ".join(text.split()))


_MARKDOWN_LITERAL = str.maketrans(
    {char: f"&#{ord(char)};" for char in "\\&|`[]<>!*_~#"}
)


def _literal(text: str) -> str:
    """把来源标记作为单元格文字，禁止链接、HTML 或竖线改变答案结构。"""
    return _display(text).translate(_MARKDOWN_LITERAL)


def _refs(ids: Sequence[str]) -> str:
    return "".join(f"[{item}]" for item in dict.fromkeys(ids))


@dataclass(frozen=True)
class Passage:
    topic: str
    text: str
    ids: list[str]
    ordered: bool = False
    section: tuple[str, ...] = ()
    unparsed: bool = False

    @property
    def key(self) -> tuple[str, ...]:
        """保留结构化归属，避免不同角色下的同名字段被合并。"""
        return (*self.section, self.topic)

    @property
    def context(self) -> tuple[str, ...]:
        """未知句以末级章节作为展示标题；恢复其完整章节/产品归属供筛选。"""
        return self.key if self.unparsed and self.topic != self.text else self.section


_STEP = re.compile(
    r"^(?:步骤\s*[零一二三四五六七八九十百\d]+|第\s*[零一二三四五六七八九十百\d]+\s*步|step\s+\d+\b)",
    re.I,
)
_NUMBERED = re.compile(
    r"^(?:\d{1,3}(?:\.(?!\d)|[、)）])|[①-⑳]|[一二三四五六七八九十]+、)\s*\S"
)
_PROCEDURE = re.compile(
    r"步骤|排查|排障|操作顺序|操作流程|故障处理|操作方法|troubleshoot|procedure|steps",
    re.I,
)
_REQUEST_STEPS = re.compile(
    r"排查步骤|排障步骤|操作步骤|排查顺序|操作顺序|排障顺序|troubleshooting steps|step.by.step",
    re.I,
)


def _table_cells(line: str) -> list[str]:
    """Markdown 表格的转义竖线属于单元内容。"""
    if "|" not in line:
        return []
    return [
        cell.strip().replace(r"\|", "|")
        for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))
    ]


def _root_label(heading: str, product_version: str | None) -> str:
    """对齐一级标题末尾独立的数值版本。型号中的数字、裸整数及子标题均保留。"""
    if not product_version or not re.fullmatch(
        r"v?[0-9]+(?:\.[0-9]+)*", product_version, re.I
    ):
        return heading
    suffix = re.search(r"(?:\s+([^\s()（）]+)|\(([^()]+)\)|（([^（）]+)）)$", heading)
    if suffix is None:
        return heading
    token = next(group for group in suffix.groups() if group is not None)
    if not re.fullmatch(r"v[0-9]+(?:\.[0-9]+)*|[0-9]+(?:\.[0-9]+)+", token, re.I):
        return heading
    # 只接受 v 前缀、尾随 .0 的写法差异，不把 v1 视作 v10 或 v1.1。
    numeric_token = re.sub(r"(?:\.0)+$", "", token.lower().removeprefix("v"))
    numeric_version = re.sub(
        r"(?:\.0)+$", "", product_version.lower().removeprefix("v")
    )
    if numeric_token != numeric_version:
        return heading
    return heading[: suffix.start()].rstrip() or heading


def _passages(chunks: Sequence[Citation]) -> list[Passage]:
    """按原文偏移去重重叠块，跨块的同一行保留所有支撑引用。"""
    groups: list[list[Citation]] = []
    for chunk in chunks:
        if not groups or chunk.start_offset > groups[-1][-1].end_offset:
            groups.append([])
        groups[-1].append(chunk)
    passages: list[Passage] = []
    root_heading, root_label = "", ""
    for group in groups:
        offset = group[0].start_offset
        end = offset
        parts: list[str] = []
        for chunk in group:
            parts.append(chunk.text[max(0, end - chunk.start_offset) :])
            end = max(end, chunk.end_offset)
        lines = "".join(parts).splitlines(keepends=True)
        headers: list[str] = []
        divider_index = -1
        procedure_section = False
        headings: list[tuple[int, str, list[str]]] = []
        subheading = ""
        subheading_ids: list[str] = []
        header_ids: list[str] = []
        for index, line in enumerate(lines):
            stop = offset + len(line)
            supporting = [
                c for c in group if c.start_offset < stop and c.end_offset > offset
            ]
            offset = stop
            content = line.strip()
            if index == divider_index:
                continue
            ids = [c.id for c in supporting]
            heading = re.fullmatch(r"(#{1,6})\s+(.+)", content)
            if heading:
                depth = len(heading[1])
                headings = [entry for entry in headings if entry[0] < depth]
                headings.append((depth, heading[2], ids))
                if depth == 1:
                    root_heading = heading[2]
                    root_label = _root_label(
                        root_heading, supporting[0].product_version
                    )
                subheading, subheading_ids = "", []
            section = tuple(
                supporting[0].title_path or [label for _, label, _ in headings]
            )
            if section and section[0] == root_heading:
                section = (root_label, *section[1:])
            if subheading:
                section = (*section, subheading)
            section_ids = [
                eid for _, _, anchors in headings for eid in anchors
            ] + subheading_ids
            cells = _table_cells(content)
            if cells and index + 1 < len(lines):
                divider = _table_cells(lines[index + 1])
                if len(divider) == len(cells) and all(
                    re.fullmatch(r":?-+:?", cell) for cell in divider
                ):
                    headers, divider_index, header_ids = cells, index + 1, ids
                    continue
            ordered = False
            unparsed = False
            if headers and len(cells) == len(headers) and len(cells) > 1:
                topic = cells[0]
                section = (*section, headers[0])
                ids = list(dict.fromkeys([*header_ids, *ids]))
                body = "；".join(
                    f"{head}：{value}"
                    for head, value in zip(headers[1:], cells[1:], strict=True)
                )
                ordered = bool(
                    (
                        re.fullmatch(r"步骤|step", headers[0], re.I)
                        or (
                            procedure_section and re.fullmatch(r"顺序|序号", headers[0])
                        )
                    )
                    and re.fullmatch(r"\d+", topic)
                )
                if ordered:
                    body = f"{topic}. {body}"
            else:
                headers = []
                if not content:
                    continue
                title = supporting[0].title_path
                text = re.sub(r"^#{1,6}\s+", "", content)
                if (
                    text != content
                    or content.endswith(("：", ":"))
                    or _REQUEST_STEPS.fullmatch(text)
                ):
                    procedure_section = bool(_PROCEDURE.search(text))
                if _STEP.match(text) or (
                    _NUMBERED.match(text)
                    and (
                        procedure_section
                        or any(_PROCEDURE.search(name) for name in title)
                    )
                ):
                    topic, body, ordered = "有序条目", text, True
                elif text != content:
                    continue
                elif content.endswith(("：", ":")):
                    subheading, subheading_ids = content[:-1].strip(), ids
                    continue
                else:
                    section, topic, body, unparsed = _line_item(
                        content, section, supporting[0].product_version
                    )
            passages.append(
                Passage(
                    _display(topic),
                    _display(body),
                    list(dict.fromkeys([*section_ids, *ids])),
                    ordered,
                    section,
                    unparsed,
                )
            )
    return passages


def _line_item(
    content: str, section: tuple[str, ...], product_version: str | None
) -> tuple[tuple[str, ...], str, str, bool]:
    field = re.fullmatch(r"\s*(?:[-*]\s+)?([^:：=]{1,64})\s*[:：=]\s*(.+)", content)
    if field:
        return section, field[1].strip(), field[2].strip(), False
    statement = content
    # 先保留产品/角色上下文，未知句也必须沿用；只移除精确匹配的版本前缀。
    if product_version:
        version = re.escape(product_version.removeprefix("v"))
        prefix = re.match(rf"([\w.-]+)\s+v?{version}(?![A-Za-z0-9_.])\s*", statement)
        if prefix:
            section = (*section, prefix[1])
            statement = statement[prefix.end() :]
    prose = _prose_field(statement)
    if prose is not None:
        return section, prose, content, False
    return section[:-1], section[-1] if section else content, content, True


def _prose_field(content: str) -> str | None:
    """只识别明确的单句主语，不删原文、不推测同义字段或条件的适用范围。"""
    statement = content.rstrip("。.!！")
    if re.search(r"[。!?！？；;]|(?:如果|假如|可能|建议|应当|若|或者)", statement):
        return None
    field = re.fullmatch(
        r"([-*]\s+)?([\w\u4e00-\u9fff]{2,64}?)(?:为|是|使用|采用)(.+)",
        statement,
    )
    if field is None:
        return None
    topic = re.sub(r"参数(?:改名|名)?$", "", field[2])
    return topic or None


def _field_in_question(field: str, question: str) -> bool:
    """允许问题省略默认值/请求等修饰语；不改变用于对齐的字段与角色。"""
    if field and field.casefold() in question:
        return True
    short = _focus_label(field)
    return len(short) >= 2 and short in question


def _focus_label(field: str) -> str:
    """仅用于筛选同一问题的字段，不用于认定两项原文可以配对。"""
    return re.sub(r"默认|请求|参数|设置|配置", "", field).casefold()


def _related_unparsed(unit: Passage, topic: tuple[str, ...]) -> bool:
    """同一章节中提到目标字段的未知句保留条件，不能当作缺少说明。"""
    return (
        unit.unparsed
        and unit.context == topic[:-1]
        and _field_in_question(topic[-1], unit.text.casefold())
    )


def _operation_sequence(text: str) -> bool:
    """仅将明确且不含取值、条件或状态声明的操作顺序移到补充原文。

    未命中这个窄规则仍走未知句核对，不能仅凭字段已有值就忽略附加条件。
    """
    if re.search(
        r"\d|[=:：零一二两三四五六七八九十百千万]|"
        r"为|是|到|至|默认|若|如果|假如|当|除非|只有|否则|可能|必须|不|未|无|"
        r"禁止|允许|启用|禁用|开启|关闭|支持|取决于|依赖|至少|最多|大于|小于",
        text,
    ):
        return False
    return bool(
        re.fullmatch(
            r"(?:(?:升级|迁移|切换|部署|安装|更新)(?:时|前|后)[，,]?)?"
            r"(?:先|首先)(?:替换|更新|修改|检查|确认|配置|调整)[^，,。；;]+[，,]"
            r"(?:再|然后|随后)(?:执行|进行|检查|验证|重启|启动)[^，,。；;]+[。.!！]?",
            text,
        )
    )


def _extract_summary(
    sources: Sequence[ComparisonSource],
    chunks: dict[UUID, list[Citation]],
    passages: dict[UUID, list[Passage]],
    focus: set[tuple[str, ...]],
) -> list[str]:
    lines = ["分段摘要（按版本分别摘录）"]
    for index, source in enumerate(sources, start=1):
        units = passages[source.generation_id]
        if focus:
            units = [
                unit
                for unit in units
                if unit.key in focus
                or any(_related_unparsed(unit, topic) for topic in focus)
            ]
        lines.append(f"来源 {index}")
        if not units:
            refs = _refs([c.id for c in chunks[source.generation_id]])
            lines.append(f"此版本未找到对应正文说明。{refs}")
            continue
        # 每块最多摘录三项，保留后部章节的名额。
        counts: dict[str, int] = defaultdict(int)
        for unit in units:
            if all(counts[eid] >= 3 for eid in unit.ids):
                continue
            for eid in unit.ids:
                counts[eid] += 1
            text = (
                unit.text
                if unit.key == (unit.text,)
                else f"{' / '.join(unit.key)} — {unit.text}"
            )
            excerpt = text[:180] + ("…" if len(text) > 180 else "")
            lines.append(f"- {_literal(excerpt)} {_refs(unit.ids)}")
    return lines


def _comparison_kind(values: Sequence[list[str]]) -> str:
    """只把明确相反的同项声明标作冲突，数值变化本身只表示版本差异。"""
    present = [value for value in values if value]
    if any(len(value) > 1 for value in present):
        return "需核对（同一位置有多条记录，已保留原顺序，无法唯一配对）"
    if all(value == present[0] for value in present):
        return "共同项" if all(values) else "说明缺失"
    missing = "；另有来源缺少同名项" if not all(values) else ""
    # 对任意自然语言无法证明语义矛盾时保留原文，避免猜测。
    poles = [
        ("支持", "不支持"),
        ("启用", "禁用"),
        ("是", "否"),
        ("必须", "禁止"),
        ("true", "false"),
        ("enabled", "disabled"),
        ("yes", "no"),
        ("supported", "unsupported"),
        ("required", "forbidden"),
    ]
    normalized = [value[0].strip("。.!！").casefold() for value in present]
    for yes, no in poles:
        if yes in normalized and no in normalized:
            return "冲突（同项原文表述相反，请按版本分别核验）" + missing
    return "差异（表述不一致，请按版本分别核验）" + missing


def _render_scope(
    task: Literal["compare", "summary"],
    sources: Sequence[ComparisonSource],
    citations: Sequence[Citation],
    question: str,
) -> tuple[str, str]:
    chunks: dict[UUID, list[Citation]] = defaultdict(list)
    for citation in citations:
        chunks[citation.generation_id].append(citation)
    passages = {gid: _passages(group) for gid, group in chunks.items()}
    topics = list(
        dict.fromkeys(unit.key for units in passages.values() for unit in units)
    )
    question_text = question.casefold()
    field_matches = {
        unit.key
        for units in passages.values()
        for unit in units
        if not unit.unparsed and _field_in_question(unit.topic, question_text)
    }
    section_matches = {
        unit.key
        for units in passages.values()
        for unit in units
        if any(part and part.casefold() in question_text for part in unit.context)
    }
    # 逐字段限定角色；一项写有产品前缀，不能让问题中的另一字段被排除。
    scoped_fields = {_focus_label(key[-1]) for key in field_matches & section_matches}
    focus = {
        key
        for key in field_matches
        if key in section_matches or _focus_label(key[-1]) not in scoped_fields
    } or section_matches
    scope = ["覆盖范围（仅限下列已选文档版本的已收录全文）"]
    coverage: dict[UUID, str] = {}
    for index, source in enumerate(sources, start=1):
        refs = _refs([c.id for c in chunks[source.generation_id]])
        coverage[source.generation_id] = refs
        state = "当前" if source.state == "current" else "历史"
        scope.append(
            f"{index}. {_literal(source.filename)} · {_literal(source.product_version or '版本未知')} · {state}版本 {refs}"
        )
    if _REQUEST_STEPS.search(question):
        scope.append("按版本摘录原文有序条目（保留原编号，请从引用核对适用条件和续行）")
        found = False
        for index, source in enumerate(sources, start=1):
            scope.append(
                f"\n**来源 {index} · {_literal(source.filename)} · {_literal(source.product_version or '版本未知')}**\n"
            )
            steps = [item for item in passages[source.generation_id] if item.ordered]
            if steps:
                found = True
                scope.extend(
                    f"原文　{_literal(item.text)} {_refs(item.ids)}  " for item in steps
                )
            else:
                scope.append(
                    f"该版本未找到明确编号的排查或操作步骤。{coverage[source.generation_id]}"
                )
        return "answered" if found else "insufficient_evidence", "\n".join(scope)
    if focus:
        scope.append(
            "问题匹配的比较项："
            + "、".join(_literal(" / ".join(t)) for t in topics if t in focus)
        )
    else:
        scope.append("问题未指定可精确匹配的字段或小节，按所选版本整理。")
    if not topics:
        return "insufficient_evidence", "\n".join([*scope, "未找到可摘录的正文说明。"])
    if task == "summary":
        return "answered", "\n".join(
            scope + _extract_summary(sources, chunks, passages, focus)
        )
    selected = [topic for topic in topics if not focus or topic in focus]
    if len(selected) > 64:
        return "needs_clarification", "\n".join(
            [*scope, "比较项超过 64 项，请指定字段或缩小范围。"]
        )
    scope.append("逐项对照（按同名字段、小节或相同原句对齐；缺少同名项不能推定不支持）")
    columns = [
        f"来源 {index} · {_literal(source.product_version or '版本未知')}"
        for index, source in enumerate(sources, start=1)
    ]
    scope.extend(
        [
            "",
            "| 比较项 | " + " | ".join(columns) + " | 结论 |",
            "|" + "---|" * (len(columns) + 2),
        ]
    )
    conflict = False
    supplementary: list[tuple[int, Passage]] = []
    for topic in selected:
        cells: list[str] = []
        values: list[list[str]] = []
        uncertain = False
        for source_index, source in enumerate(sources, start=1):
            matches = [
                unit for unit in passages[source.generation_id] if unit.key == topic
            ]
            values.append([unit.text for unit in matches])
            cell = "；".join(
                f"{_literal(unit.text)} {_refs(unit.ids)}" for unit in matches
            )
            related = [
                unit
                for unit in passages[source.generation_id]
                if unit.key not in selected and _related_unparsed(unit, topic)
            ]
            unresolved = []
            for unit in related:
                if _operation_sequence(unit.text):
                    entry = (source_index, unit)
                    if entry not in supplementary:
                        supplementary.append(entry)
                else:
                    unresolved.append(unit)
            if unresolved:
                uncertain = True
                excerpts = "；".join(
                    f"{_literal(unit.text)} {_refs(unit.ids)}" for unit in unresolved
                )
                cell = (
                    (cell + "；" if cell else "")
                    + "无法安全对齐的相关原文："
                    + excerpts
                )
            elif not matches:
                cell = (
                    "未明确字段值，相关操作原文另列 " if related else "未找到说明 "
                ) + coverage[source.generation_id]
            cells.append(cell)
        kind = (
            "需核对（相关原文无法安全对齐，请保留条件分别核验）"
            if uncertain
            else _comparison_kind(values)
        )
        conflict |= kind.startswith("冲突")
        scope.append(
            "| " + " | ".join([_literal(" / ".join(topic)), *cells, kind]) + " |"
        )
    if supplementary:
        scope.extend(["", "相关操作原文（不作为字段值比较）"])
        scope.extend(
            f"- 来源 {index}：{_literal(unit.text)} {_refs(unit.ids)}"
            for index, unit in supplementary
        )
    return "conflicting_evidence" if conflict else "answered", "\n".join(scope)


async def stream_scoped(
    engine: Engine,
    actor_id: UUID,
    session_token: SecretStr,
    task: Literal["compare", "summary"],
    knowledge_base_ids: Sequence[UUID],
    generation_ids: Sequence[UUID],
    question: str,
) -> AsyncGenerator[ChatEvent]:
    """受控范围任务：访问前、证据释放前和最终回答前均复核明确代次。"""
    minimum = 2 if task == "compare" else 1
    if not minimum <= len(set(generation_ids)) == len(generation_ids) <= MAX_SOURCES:
        raise ValueError("所选代次数量无效或重复")
    started = time.monotonic()
    cancelled = Event()

    def load(
        read: bool = False,
    ) -> tuple[list[ComparisonSource], list[Citation], str | None]:
        if resolve_session(engine, session_token.get_secret_value()).id != actor_id:
            raise UnauthenticatedError("请重新登录")
        with Session(engine) as session, session.begin():
            sources = _selected_sources(
                session, actor_id, knowledge_base_ids, generation_ids
            )
            evidence, limit = _read_scope(session, sources) if read else ([], None)
        return sources, evidence, limit

    yield ChatEvent("start", {"request_id": str(uuid4())})
    yield ChatEvent("status", {"stage": "retrieving"})
    sources, citations, limit = await complete_thread(lambda: load(True), cancelled)
    if limit is None:
        status, answer = _render_scope(task, sources, citations, question)
    else:
        status, answer = "needs_clarification", limit
    current, _, _ = await complete_thread(load, cancelled)
    if sources != current:
        raise ConflictError("所选代次状态已改变")
    yield ChatEvent("evidence", {"citations": [asdict(c) for c in citations]})
    current, _, _ = await complete_thread(load, cancelled)
    if sources != current:
        raise ConflictError("所选代次状态已改变")
    yield ChatEvent(
        "done",
        {
            "status": status,
            "answer": answer,
            "citation_ids": [c.id for c in citations],
            "usage": None,
            "timings": {"total_ms": round((time.monotonic() - started) * 1000)},
        },
    )
