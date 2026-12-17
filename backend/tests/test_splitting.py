import pytest

from zhiju.file_rag.splitting import split_text


def test_markdown_keeps_heading_path_code_and_source_positions() -> None:
    text = "# 配置\n介绍\n\n## Python\n```python\n# not a heading\nx = 1\n```\n结束\n"
    chunks = split_text(text, markdown=True, chunk_size=80, chunk_overlap=10)
    code = next(chunk for chunk in chunks if "x = 1" in chunk.text)
    assert code.text == "```python\n# not a heading\nx = 1\n```\n"
    assert code.title_path == ("配置", "Python")
    assert (code.start_line, code.end_line) == (5, 8)
    for chunk in chunks:
        assert text[chunk.start_offset : chunk.end_offset] == chunk.text
    assert chunks == split_text(text, markdown=True, chunk_size=80, chunk_overlap=10)


@pytest.mark.parametrize("markdown", [True, False])
def test_long_repeated_unicode_text_has_bounded_lossless_spans(markdown: bool) -> None:
    text = "同一段落。\r\n" * 80 + "长" * 300
    chunks = split_text(text, markdown=markdown, chunk_size=100, chunk_overlap=15)
    covered: set[int] = set()
    for chunk in chunks:
        assert 0 < len(chunk.text) <= 100
        assert text[chunk.start_offset : chunk.end_offset] == chunk.text
        covered.update(range(chunk.start_offset, chunk.end_offset))
    assert covered == set(range(len(text)))
    assert len(chunks) > 1


def test_empty_text_and_invalid_bounds() -> None:
    assert split_text(" \n\t") == []
    with pytest.raises(ValueError):
        split_text("text", chunk_size=10, chunk_overlap=10)


def test_markdown_carriage_return_lines_and_whitespace_segments() -> None:
    text = "# 标题\r```py\rx=1\r```\r   \r## 第二节\r结束"
    chunks = split_text(text, markdown=True)
    code = next(chunk for chunk in chunks if "x=1" in chunk.text)
    assert (code.start_line, code.end_line) == (2, 4)
    assert all(chunk.text.strip() for chunk in chunks)
    assert chunks[-1].title_path == ("标题", "第二节")


def test_short_repeated_chunks_do_not_reuse_previous_source_position() -> None:
    text = "\n\nb\n\nb\na bbbbaaaab\ra\r\r\ra "
    chunks = split_text(text, chunk_size=20, chunk_overlap=17)
    covered = {
        index
        for chunk in chunks
        for index in range(chunk.start_offset, chunk.end_offset)
    }
    assert all(
        index in covered for index, char in enumerate(text) if not char.isspace()
    )


def test_default_overlap_covers_repeated_paragraph_before_long_text() -> None:
    text = "Intro\n\nRepeat\n\nRepeat\n" + "x" * 999
    chunks = split_text(text)
    covered = {
        index
        for chunk in chunks
        for index in range(chunk.start_offset, chunk.end_offset)
    }
    assert all(
        index in covered for index, char in enumerate(text) if not char.isspace()
    )
