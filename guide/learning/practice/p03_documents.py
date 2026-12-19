"""第 3 章。比较字节、分段和页码，合成 PDF 只在内存中存在。"""

from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from runpy import run_path

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.ocr import OcrOptions, parse_pdf_with_ocr
from zhiju.file_rag.splitting import split_text

APP = Path(__file__).resolve().parents[3] / "app"


def compare_bytes() -> None:
    """只换一个错误码，比较长度、解码结果和摘要。"""
    text = "HTTP 503 重试"
    raw = text.encode("utf-8")
    changed = raw.replace(b"503", b"401")
    print(len(text), len(raw), len(changed))
    print(raw.decode("utf-8") == text)
    print(sha256(raw).hexdigest() == sha256(changed).hexdigest())


def inspect_sections() -> None:
    """在同一份原文上切换 Markdown 结构识别，检查切分区间。"""
    p = APP / "docs/examples/星桥网关运维手册.md"
    text = p.read_bytes().decode("utf-8-sig")
    print(p.name, len(text))
    for structured in (False, True):
        parts = split_text(text, markdown=structured)
        print("markdown =", structured, "chunks =", len(parts))
        for c in parts:
            print(c.start_line, c.end_line, c.start_offset, c.end_offset, c.title_path)
            assert text[c.start_offset : c.end_offset] == c.text
            if "503" in c.text:
                print(c.text)


def inspect_overlap() -> None:
    """用肉眼可数的字符还原相邻两个窗口的重叠范围。"""
    for c in split_text("0123456789ABCDEFGHIJ", chunk_size=8, chunk_overlap=2):
        print(c.text, c.start_offset, c.end_offset)


def inspect_pages() -> None:
    """只借用项目测试中造 PDF 的函数，不需要 OCR 模型。"""
    helpers = run_path(str(APP / "backend/tests/test_format_parsing.py"))
    pdf_bytes: Callable[..., bytes] = helpers["pdf_bytes"]
    data = pdf_bytes("HTTP 503: retry up to 3 times", "HTTP 401: do not retry")
    parsed = parse_pdf_with_ocr(data, OcrOptions(enabled=False))
    print(parsed.text)
    print("review", parsed.needs_review)
    for part in split_text(parsed.text, markdown=True, native_format=True):
        if "401" in part.text:
            print(part.title_path, part.start_line, part.end_line)
    try:
        parse_pdf_with_ocr(pdf_bytes("HTTP 503", ""), OcrOptions(enabled=False))
    except InvalidDocumentError as error:
        print(type(error).__name__, str(error))
    else:
        raise AssertionError("第二页没有可提取文字，应提示需要 OCR")


if __name__ == "__main__":
    print("原件字节")
    compare_bytes()
    print("结构与行号")
    inspect_sections()
    print("窗口重叠")
    inspect_overlap()
    print("PDF 分页与缺字页")
    inspect_pages()
