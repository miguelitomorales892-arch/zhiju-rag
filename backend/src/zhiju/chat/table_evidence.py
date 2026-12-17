"""按原始网格寻找问题提到的行，并在引用范围内对应多层列头。"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby
from uuid import UUID

from zhiju.chat.types import Citation
from zhiju.file_rag.lexical import lexical_text
from zhiju.file_rag.pdf_tables import PdfTable
from zhiju.knowledge_base.retrieval_types import SearchHit

type Grid = list[list[str]]
type ColumnPath = tuple[str, ...]
_NUMBER = re.compile(r"[-+−]?[¥￥$€]?[\d,.]+[%％‰]?")


def _grid(table: PdfTable, hit: SearchHit) -> Grid:
    """合并格按真实跨度展开。续页缺少的分隔线通过首张表的列边界映射。"""
    rows = [[""] * table.header_columns[-1] for _ in range(len(table.y) - 1)]
    for cell in table.cells:
        start = cell.start_offset - hit.start_offset
        end = cell.end_offset - hit.start_offset
        if not 0 <= start < end <= len(hit.text):
            continue
        value = " ".join(hit.text[start:end].split())
        left = table.header_columns[cell.column]
        right = table.header_columns[cell.column + cell.column_span]
        for row in rows[cell.row : cell.row + cell.row_span]:
            row[left:right] = [value] * (right - left)
    return rows


def _named(label: str, question: str) -> bool:
    """编号按完整标识符匹配，中文名称忽略排版换行和行首层级符号。"""
    name = label.lstrip(" -–—•·").rstrip("*").casefold()
    if not name or _NUMBER.fullmatch(name):
        return False
    if name.isascii():
        return bool(
            re.search(r"(?<![a-z0-9_])" + re.escape(name) + r"(?![a-z0-9_])", question)
        )
    key = name.replace(" ", "")
    return len(key) >= 2 and key in question.replace(" ", "")


@dataclass(frozen=True)
class TableMatch:
    header: SearchHit
    page: SearchHit
    number: int
    score: int
    labels: list[ColumnPath]
    rows: Grid


def _labels(header: Grid) -> list[ColumnPath]:
    """保留逐列层级，原文的斜杠（如单位）不作为层级分隔符。"""
    levels = [row for row in header if len(set(row)) > 1]
    if not levels:
        return []
    return [
        tuple(dict.fromkeys(v for v in col if v)) for col in zip(*levels, strict=True)
    ]


def _selected_rows(rows: Grid, query: str) -> Grid:
    # 同一张表共用数值区起点。首格为文本或空值时，不能把它当作行名。
    first = min(
        (i for row in rows for i, v in enumerate(row[1:], 1) if _NUMBER.fullmatch(v)),
        default=0,
    )
    if not first:
        return []
    selected: list[tuple[set[str], list[str]]] = []
    parents: set[str] = set()
    for row in rows:
        names = list(dict.fromkeys(v for v in row[:first] if _named(v, query)))
        if names:
            selected.append((set(names), row))
            parents.update(names[:-1])
    # 已指定子项的类别只展开目标行。其余行仍可在原文中核对。
    return [row for labels, row in selected if labels - parents]


def match_tables(
    hits: Sequence[SearchHit], tables: dict[UUID, list[PdfTable]], query: str
) -> list[TableMatch]:
    """按代次和表号关联各页，允许多条目标行分别落在表头页和续页。"""
    groups: dict[tuple[UUID, int, int], dict[int, tuple[SearchHit, Grid]]] = {}
    for hit in hits:
        for table in tables.get(hit.upload_id, ()):
            if (
                table.cells
                and hit.start_offset <= table.cells[0].start_offset
                and table.cells[-1].end_offset <= hit.end_offset
            ):
                key = hit.generation_id, table.number, table.header_page
                groups.setdefault(key, {})[table.page] = hit, _grid(table, hit)
    matches = []
    terms = set(lexical_text(query).split())
    for (_, number, first_page), pages in groups.items():
        if first_page not in pages:
            continue
        header, top = pages[first_page]
        start = next(
            (
                i
                for i, row in enumerate(top)
                if any(_NUMBER.fullmatch(v) for v in row[1:])
            ),
            len(top),
        )
        labels = _labels(top[:start])
        if not labels:
            continue
        # 先在整张表中确定行名与子项，随后按实际数据页拆分引用。
        pages[first_page] = header, top[start:]
        data = [
            row for _, grid in pages.values() for row in grid if len(row) == len(labels)
        ]
        selected = {tuple(row) for row in _selected_rows(data, query.casefold())}
        headings = " ".join(dict.fromkeys(path[0] for path in labels if path))
        score = len(terms.intersection(lexical_text(headings).split()))
        for hit, grid in pages.values():
            rows = [row for row in grid if tuple(row) in selected]
            if rows:
                matches.append(TableMatch(header, hit, number, score, labels, rows))
    return sorted(matches, key=lambda m: -m.score)


_DATE = re.compile(
    r"(?<!\d)(\d{4})\s*[年./-]\s*(\d{1,2})(?!\d)"
    r"(?:\s*[月./-]\s*(\d{1,2})(?!\d))?"
)
_VERSION = re.compile(r"(?<![a-z0-9])v\d+(?:\.\d+)*(?![a-z0-9])", re.I)


def _periods(text: str, *, include_month: bool = False) -> set[str]:
    """按提问的日期精度匹配，明确问某一天时不能只匹配到同月。"""
    keys = set(_VERSION.findall(text.casefold()))
    keys.update(re.findall(r"(?<!\d)\d{4}(?=\s*年(?!\s*\d{1,2}\s*月))", text))
    for year, month, day in _DATE.findall(text):
        if include_month:
            keys.add(year)
        period = f"{year}-{int(month):02}"
        if day:
            keys.add(f"{period}-{int(day):02}")
        if include_month or not day:
            keys.add(period)
    return keys


def _version_sources(
    pages: Sequence[SearchHit], generations: set[UUID], query: str
) -> dict[UUID, SearchHit | None]:
    """文件名或版本命中时无需额外引用。只有正文标明日期时保留对应的原文。"""
    keys = _periods(query)
    sources: dict[UUID, SearchHit | None] = {}
    if not keys:
        return sources
    for page in pages:
        generation = page.generation_id
        if generation not in generations or generation in sources:
            continue
        name = f"{page.filename} {page.product_version or ''}"
        if keys.intersection(_periods(name, include_month=True)):
            sources[generation] = None
        elif keys.intersection(_periods(page.text, include_month=True)):
            sources[generation] = page
    return sources


def _clause(
    pages: Sequence[SearchHit], selected: dict[UUID, SearchHit], query: str
) -> SearchHit | None:
    """用同一文件中能补充问题条件的正文或脚注，避免相似表头反复得分。"""

    def terms(text: str) -> set[str]:
        return {t for t in lexical_text(text).split() if len(t) > 1 and not t.isdigit()}

    def prose(hit: SearchHit) -> set[str]:
        return terms(
            " ".join(line for line in hit.text.splitlines() if not line.startswith("|"))
        )

    # 表头出现某个术语，并不表示已经取到了说明该术语适用范围的正文。
    missing = terms(query)
    for hit in selected.values():
        if hit.generation_id == pages[0].generation_id:
            missing.difference_update(prose(hit))
    best = None
    best_score = 0
    for page in pages:
        if page.chunk_id in selected:
            continue
        score = len(missing.intersection(prose(page)))
        if score > best_score:
            best, best_score = page, score
    return best


def prioritize_tables(
    ranked: list[SearchHit],
    matches: list[TableMatch],
    pages: Sequence[SearchHit],
    query: str,
) -> list[SearchHit]:
    """先覆盖明确提及的版本及其目标行，再按原排名补充正文和其他来源。"""
    if not ranked or (not matches and ranked[0].document_type != "pdf"):
        return ranked
    chosen: dict[UUID, SearchHit] = {}
    by_generation: dict[UUID, list[TableMatch]] = {}
    for match in matches:
        by_generation.setdefault(match.page.generation_id, []).append(match)
    lead = ranked[0]
    # 只问适用条件时可能没有字面行名，仍从各版原始命中出发补同版条款。
    anchors: dict[UUID, SearchHit] = {}
    for hit in ranked:
        if hit.document_type == "pdf":
            anchors.setdefault(hit.generation_id, hit)
    # 多份文件可能在同一天生效。表格已有目标行时，日期只在相关表或首条命中内排序。
    if matches:
        sources = _version_sources(pages, {*by_generation, lead.generation_id}, query)
    else:
        sources = _version_sources(pages, set(anchors), query)
        # 普通条款可按文件名或版本字段切换来源，正文中偶然出现的日期不足以跨文件。
        sources = {
            key: page
            for key, page in sources.items()
            if page is None or key == lead.generation_id
        }
        if not sources:
            return ranked

    def include(match: TableMatch) -> None:
        for piece in (match.header, match.page):
            chosen.setdefault(piece.chunk_id, piece)

    # 各个明确版本先分到一组表头和数据页，未指定版本时从重排首条开始。
    focus = sources or {lead.generation_id: None}
    for generation in focus:
        if generation in by_generation:
            include(by_generation[generation][0])
        else:
            anchor = anchors.get(generation, lead)
            chosen[anchor.chunk_id] = anchor

    for generation, source in focus.items():
        group = by_generation.get(generation, [])
        for match in group[1:]:
            if match.number == group[0].number:
                include(match)
        if source:
            chosen.setdefault(source.chunk_id, source)

    # 先补同版条款，再允许次要表格或其他版本占用剩余位置。
    for generation in focus:
        same = [
            p
            for p in pages
            if p.generation_id == generation and p.document_type == "pdf"
        ]
        if same and (clause := _clause(same, chosen, query)):
            chosen.setdefault(clause.chunk_id, clause)
    for generation in sources:
        for match in by_generation.get(generation, [])[1:]:
            if match.score:
                include(match)
    for hit in ranked:
        if not sources and (pairs := by_generation.pop(hit.generation_id, None)):
            include(pairs[0])
        chosen.setdefault(hit.chunk_id, hit)
    return list(chosen.values())


def _format_rows(
    refs: str, labels: list[ColumnPath], rows: Grid, remaining: int
) -> str:
    """多行共用一份列序，保留空格位置，单行只给出非空的列名和值。"""
    if len(rows) == 1:
        # 同一上层列头只写一次，避免不同分组下的同名子列串值。
        parts = [refs]
        cells = zip(labels, rows[0], strict=True)
        for parent, group in groupby(cells, key=lambda cell: cell[0][:-1]):
            fields = []
            for label, value in group:
                if value:
                    fields.append(f"{label[-1]}={value}" if label else value)
            if fields:
                text = " · ".join(dict.fromkeys(fields))
                parts.append(f"{'/'.join(parent)}（{text}）" if parent else text)
        return " · ".join(parts)
    hint = refs + " · " + " | ".join("/".join(path) for path in labels)
    for row in rows:
        line = "\n" + " | ".join(v or "∅" for v in row)
        if len(hint) + len(line) > remaining:
            break
        hint += line
    return hint if "\n" in hint else ""


def table_rows(citations: Sequence[Citation], matches: list[TableMatch]) -> list[str]:
    """读表提示只按已入模引用顺序组织，表头和数据页缺任意一项就沿用原文。"""
    ids = {c.chunk_id: c for c in citations}
    visible = [
        m
        for m in matches
        if all(
            p.chunk_id in ids
            and ids[p.chunk_id].start_offset == p.start_offset
            and ids[p.chunk_id].end_offset >= p.end_offset
            for p in (m.header, m.page)
        )
    ]
    hints = []
    remaining = 1200
    for match in sorted(visible, key=lambda m: ids[m.page.chunk_id].id):
        refs = "".join(
            dict.fromkeys(f"[{ids[p.chunk_id].id}]" for p in (match.header, match.page))
        )
        hint = _format_rows(refs, match.labels, match.rows, remaining)
        if hint and len(hint) <= remaining:
            hints.append(hint)
            remaining -= len(hint)
    return hints
