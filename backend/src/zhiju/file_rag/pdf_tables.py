"""从 PDF 的实线网格恢复单元格。坐标以 MediaBox 左上为原点，偏移指向索引原文。"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import chain
from typing import Any

from pydantic import BaseModel
from pypdf import PageObject, Transformation
from pypdf._text_extraction._layout_mode._fixed_width_page import recurse_to_target_op
from pypdf._text_extraction._layout_mode._text_state_manager import TextStateManager
from pypdf.generic import ContentStream


class PdfCell(BaseModel):
    row: int
    column: int
    row_span: int
    column_span: int
    start_offset: int = 0
    end_offset: int = 0


class PdfTable(BaseModel):
    page: int
    number: int
    header_page: int
    x: list[float]
    y: list[float]
    header_columns: list[int]
    cells: list[PdfCell]


type Point = tuple[float, float]
type Rule = tuple[float, float, float]  # 固定坐标、线段起止坐标
# PDF 操作数由 pypdf 解码，具体类型由操作符决定。
type Operations = list[tuple[list[Any], bytes]]
type CellText = dict[tuple[int, int], str]
TOLERANCE = 1.0  # PDF 边线常在交点处多画半个线宽


def _rules(ops: Operations, page: PageObject) -> tuple[list[Rule], list[Rule]]:
    """提取实际描边与细长填充线，排除逐格绘制的底色、裁剪框。"""
    horizontal: list[Rule] = []
    vertical: list[Rule] = []
    matrix = Transformation(
        (1, 0, 0, -1, -float(page.mediabox.left), float(page.mediabox.top))
    )
    stack: list[Transformation] = []
    path: list[tuple[Point, Point]] = []
    filled: list[tuple[Point, Point]] = []
    start = last = (0.0, 0.0)

    def point(x: float, y: float) -> Point:
        a, b = matrix.apply_on((x, y))
        return round(float(a), 2), round(float(b), 2)

    for args, op in ops:
        if op == b"q":
            stack.append(matrix)
        elif op == b"Q" and stack:
            matrix = stack.pop()
        elif op == b"cm":
            a, b, c, d, e, f = map(float, args)
            matrix = Transformation((a, b, c, d, e, f)).transform(matrix)
        elif op == b"re":
            x, y, w, h = map(float, args)
            start = last = point(x, y)
            other = point(x + w, y + h)
            p, q = point(x + w, y), point(x, y + h)
            path.extend(((start, p), (p, other), (other, q), (q, start)))
            filled.append((start, other))
        elif op == b"m":
            start = last = point(args[0], args[1])
        elif op in (b"l", b"h", b"s", b"b", b"b*"):
            dest = point(args[0], args[1]) if op == b"l" else start
            path.append((last, dest))
            last = dest
        elif op in (b"c", b"v", b"y"):
            last = point(args[-2], args[-1])
        if op in (b"S", b"s", b"B", b"B*", b"b", b"b*"):
            for (x1, y1), (x2, y2) in path:
                if y1 == y2 and x1 != x2:
                    horizontal.append((y1, min(x1, x2), max(x1, x2)))
                if x1 == x2 and y1 != y2:
                    vertical.append((x1, min(y1, y2), max(y1, y2)))
            path.clear()
            filled.clear()
        elif op in (b"n", b"f", b"F", b"f*"):
            if op != b"n":
                for (x1, y1), (x2, y2) in filled:
                    if 0 < abs(y2 - y1) <= TOLERANCE < abs(x2 - x1):
                        horizontal.append(((y1 + y2) / 2, min(x1, x2), max(x1, x2)))
                    elif 0 < abs(x2 - x1) <= TOLERANCE < abs(y2 - y1):
                        vertical.append(((x1 + x2) / 2, min(y1, y2), max(y1, y2)))
            path.clear()
            filled.clear()
    return horizontal, vertical


def _borders(rules: list[Rule], axis: list[float]) -> dict[float, set[int]]:
    # 每条实线覆盖的网格区间。短线只分隔部分行或列。
    borders: dict[float, set[int]] = defaultdict(set)
    for p, lo, hi in rules:
        borders[p].update(
            i
            for i in range(len(axis) - 1)
            if lo - TOLERANCE <= axis[i] and axis[i + 1] <= hi + TOLERANCE
        )
    return borders


def _grid(horizontal: list[Rule], vertical: list[Rule], page: int) -> PdfTable | None:
    x = sorted({v[0] for v in vertical})
    y = sorted({h[0] for h in horizontal})
    if len(x) < 3 or len(y) < 3:
        return None
    rows, cols = len(y) - 1, len(x) - 1
    across, down = _borders(horizontal, x), _borders(vertical, y)
    cells: list[PdfCell] = []
    for r in range(rows):
        for c in range(cols):
            if r not in down[x[c]] or c not in across[y[r]]:
                continue
            right = next((j for j in range(c + 1, cols + 1) if r in down[x[j]]), None)
            bottom = next(
                (i for i in range(r + 1, rows + 1) if c in across[y[i]]), None
            )
            if right is None or bottom is None:
                return None
            if any(
                i not in down[x[right]] or i not in down[x[c]] for i in range(r, bottom)
            ):
                return None
            if any(
                j not in across[y[bottom]] or j not in across[y[r]]
                for j in range(c, right)
            ):
                return None
            cells.append(
                PdfCell(row=r, column=c, row_span=bottom - r, column_span=right - c)
            )
    if sum(cell.row_span * cell.column_span for cell in cells) != rows * cols:
        return None
    return PdfTable(
        page=page,
        number=0,
        header_page=page,
        x=x,
        y=y,
        header_columns=list(range(len(x))),
        cells=cells,
    )


def _tables(horizontal: list[Rule], vertical: list[Rule], page: int) -> list[PdfTable]:
    """以横竖线交点分连通区域，同页并列表格独立编号。"""
    links: dict[int, set[int]] = defaultdict(set)
    vertical = sorted(set(vertical))
    horizontal = sorted(set(horizontal))
    xs = [v[0] for v in vertical]
    for i, (y, left, right) in enumerate(horizontal):
        for j in range(
            bisect_left(xs, left - TOLERANCE), bisect_right(xs, right + TOLERANCE)
        ):
            _, top, bottom = vertical[j]
            if top - TOLERANCE <= y <= bottom + TOLERANCE:
                links[i].add(-j - 1)
                links[-j - 1].add(i)
    tables: list[PdfTable] = []
    while links:
        todo = {next(iter(links))}
        h, v = [], []
        while todo:
            key = todo.pop()
            if key in links:
                todo.update(links.pop(key))
                if key >= 0:
                    h.append(horizontal[key])
                else:
                    v.append(vertical[-key - 1])
        if grid := _grid(h, v, page):
            tables.append(grid)
    return sorted(tables, key=lambda t: (t.y[0], t.x[0]))


def _header_columns(header: PdfTable, current: PdfTable) -> list[int] | None:
    # 续页可能因合并而少一条分隔线。投影到首张表的列边界，不修改物理坐标。
    if current.cells[0].column_span == len(current.x) - 1:
        return None  # 独立通栏标题
    cols = [
        i
        for i, x in enumerate(header.x)
        if any(abs(x - z) <= TOLERANCE for z in current.x)
    ]
    if len(cols) == len(current.x) and cols[0] == 0 and cols[-1] == len(header.x) - 1:
        return cols
    return None


def _render(table: PdfTable, values: CellText, offset: int) -> str:
    """一个物理单元格只写一次，空单元格与合并格明确区分。"""
    merged: dict[tuple[int, int], str] = {}
    cells = {(c.row, c.column): c for c in table.cells}
    text = f"【表 {table.number} · 表头第 {table.header_page} 页】"
    for r in range(len(table.y) - 1):
        text += "\n|"
        for c in range(len(table.x) - 1):
            if cell := cells.get((r, c)):
                for i in range(r, r + cell.row_span):
                    for j in range(c, c + cell.column_span):
                        merged[i, j] = "↑" if i > r else "←"
                cell.start_offset = offset + len(text)
                text += values.get((r, c), "").strip()
                cell.end_offset = offset + len(text)
            else:
                text += merged[r, c]
            text += "|"
            text += "←|" * (table.header_columns[c + 1] - table.header_columns[c] - 1)
    return text


def _read_runs(
    page: PageObject, ops: Operations, grids: list[PdfTable]
) -> tuple[list[CellText], dict[float, str], int]:
    """按物理位置分配文字，同时保留表外正文和 OCR 判定需要的原生字数。"""
    # 仅这一处依赖锁定版 pypdf 的 layout 内部接口。公开 visitor 会合并不同格的文本。
    # 补齐虚拟外层图形状态的结束符，保留各次 Tj/TJ 渲染前的绝对坐标。
    _, runs = recurse_to_target_op(
        chain(ops, [([], b"Q")]),
        TextStateManager(),
        b"Q",
        page._layout_mode_fonts(),
        False,
    )
    owners = [
        {
            (r, c): (cell.row, cell.column)
            for cell in t.cells
            for r in range(cell.row, cell.row + cell.row_span)
            for c in range(cell.column, cell.column + cell.column_span)
        }
        for t in grids
    ]
    values: list[CellText] = [defaultdict(str) for _ in grids]
    lines: dict[float, str] = defaultdict(str)
    ends: dict[tuple[int, int, int], Point] = {}
    last_x = 0.0
    count = 0
    top, left = float(page.mediabox.top), float(page.mediabox.left)
    for run in sorted(runs, key=lambda t: (-round(t.ty, 1), t.tx)):
        count += sum(char.isalnum() for char in run.text)
        x, y = run.tx - left, round(top - run.ty, 1)
        for k, t in enumerate(grids):
            if t.x[0] <= x < t.x[-1] and t.y[0] <= y < t.y[-1]:
                rc = bisect_right(t.y, y) - 1, bisect_right(t.x, x) - 1
                owner = owners[k][rc]
                key = (k, *owner)
                # 换行或字距明显增大时分隔独立值，避免把上下两行数字拼成一个数。
                if key in ends:
                    end_x, end_y = ends[key]
                    if abs(end_y - y) > TOLERANCE or x - end_x > run.font_height * 0.4:
                        values[k][owner] += " "
                values[k][owner] += run.text
                ends[key] = (run.displaced_tx - left, y)
                break
        else:
            if lines[y] and x - last_x > run.font_height * 0.4:
                lines[y] += " "
            lines[y] += run.text
            last_x = run.displaced_tx - left

    return values, lines, count


def native_page(
    page: PageObject, number: int, header: PdfTable | None, next_number: int
) -> tuple[str, list[PdfTable], int]:
    """原生 PDF 页提取。无可靠网格时沿用原始 layout 结果。"""
    if "/Contents" not in page:
        return "", [], 0
    ops = ContentStream(page["/Contents"].get_object(), page.pdf, "bytes").operations
    grids = _tables(*_rules(ops, page), number) if not page.rotation else []
    if not grids:
        plain = page.extract_text(
            extraction_mode="layout",
            layout_mode_space_vertically=False,
            layout_mode_strip_rotated=False,
        )
        return plain, [], sum(char.isalnum() for char in plain)

    values, lines, count = _read_runs(page, ops, grids)
    result = ""
    tables: list[PdfTable] = []
    remaining = iter(sorted(lines.items()))
    line = next(remaining, None)
    for k, t in enumerate(grids):
        if not any(value.strip() for value in values[k].values()):
            continue
        while line and line[0] < t.y[0]:
            if line[1].strip():
                result += line[1].strip() + "\n"
            line = next(remaining, None)
        if (
            k == 0
            and header
            and t.y[0] < float(page.mediabox.height) * 0.25
            and (columns := _header_columns(header, t))
        ):
            t.number, t.header_page = header.number, header.header_page
            t.header_columns = columns
        else:
            t.number = next_number
            next_number += 1
        result += _render(t, values[k], len(result)) + "\n"
        tables.append(t)
    result += "\n".join(
        s.strip() for _, s in chain([line] if line else [], remaining) if s.strip()
    )
    return result.rstrip(), tables, count
