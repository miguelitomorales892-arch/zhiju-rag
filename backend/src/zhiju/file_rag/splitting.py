"""保留原文位置的文本切分，Markdown 标题与代码围栏优先独立分段。"""

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass

from markdown_it import MarkdownIt

SPLITTING_VERSION = "source-spans-v2"


@dataclass(frozen=True)
class TextChunk:
    """字符偏移为半开区间，行号从 1 开始且包含末行；正文是原文子串。"""

    text: str
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int
    title_path: tuple[str, ...]


def split_text(
    text: str,
    *,
    markdown: bool = False,
    native_format: bool = False,
    chunk_size: int = 1000,
    chunk_overlap: int = 100,
) -> list[TextChunk]:
    """按字符上限切分，结构段内重叠；过长代码块也受上限约束。

    Markdown 使用解析器的行映射，不将围栏内的井号识别为标题。
    空白文档返回空列表；段间不重复标题或插入任何原文不存在的字符。
    """
    if not 0 <= chunk_overlap < chunk_size <= 4096:
        raise ValueError("切分需满足 0 <= overlap < size <= 4096")
    if not text.strip():
        return []
    line_starts = [0] + [match.end() for match in re.finditer(r"\r\n|\r|\n", text)]
    boundaries, headings = (
        _markdown_boundaries(text, line_starts) if markdown else ([0, len(text)], {})
    )
    chunks: list[TextChunk] = []
    titles: list[tuple[int, str]] = []
    location: tuple[str, ...] = ()
    for start, end in zip(boundaries, boundaries[1:], strict=False):
        if start in headings:
            level, title = headings[start]
            if native_format and re.match(r"^(DOCX|HTML) · (段落|表格|块) \d+", title):
                # 提取位置独立于语义标题，不能挤掉真实六级标题。
                location = (title,)
            else:
                location = ()
                titles = [(depth, name) for depth, name in titles if depth < level]
                titles.append((level, title))
        for offset, stop in _split_spans(text, start, end, chunk_size, chunk_overlap):
            content = text[offset:stop]
            if not content.strip():
                continue
            chunks.append(
                TextChunk(
                    text=content,
                    start_offset=offset,
                    end_offset=stop,
                    start_line=bisect_right(line_starts, offset),
                    end_line=bisect_right(line_starts, stop - 1),
                    title_path=tuple(title for _, title in titles) + location,
                )
            )
    return chunks


def _split_spans(
    text: str, start: int, end: int, size: int, overlap: int
) -> Iterator[tuple[int, int]]:
    """直接切分原文区间，位置不依赖重复文本回查；短片段不强行重叠。"""
    previous_end = start
    while start < end:
        stop = min(start + size, end)
        if stop < end:
            # 新边界必须超过已覆盖位置，防止重叠区内的分隔符产生退步。
            for separator in ("\n\n", "\n", "\r", "。", "！", "？", ";", " "):
                index = text.rfind(separator, max(start, previous_end), stop)
                if index >= 0:
                    stop = index + len(separator)
                    break
        yield start, stop
        if stop == end:
            break
        previous_end = stop
        start = stop - overlap if stop - start > overlap else stop


def _markdown_boundaries(
    text: str, line_starts: list[int]
) -> tuple[list[int], dict[int, tuple[int, str]]]:
    boundaries = {0, len(text)}
    headings: dict[int, tuple[int, str]] = {}
    tokens = MarkdownIt().parse(text)
    for index, token in enumerate(tokens):
        if token.map is None or token.type not in {
            "heading_open",
            "fence",
            "code_block",
        }:
            continue
        first, last = token.map
        start = line_starts[first]
        boundaries.add(start)
        if token.type == "heading_open":
            headings[start] = (int(token.tag[1:]), tokens[index + 1].content)
        else:
            boundaries.add(line_starts[last] if last < len(line_starts) else len(text))
    return sorted(boundaries), headings
