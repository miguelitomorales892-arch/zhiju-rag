"""原生文档转规范文本；位置标记属于提取结果，不冒充原文件行号。"""

import re
from html.parser import HTMLParser
from io import BytesIO
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.table import Table

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.docx_lists import list_prefix

MAX_EXPANDED_BYTES = 64 * 1024 * 1024
MAX_OUTPUT_CHARS = 2_000_000
MAX_PDF_PAGES = 300


def validate_format(content: bytes, suffix: str) -> None:
    """上传时轻量校验签名及 ZIP 目录，不执行复杂解析或外部访问。"""
    if suffix == ".pdf" and not content.startswith(b"%PDF-"):
        raise InvalidDocumentError("PDF 文件签名无效")
    if suffix == ".docx":
        try:
            with ZipFile(BytesIO(content)) as archive:
                entries = archive.infolist()
                if (
                    len(entries) > 2000
                    or sum(e.file_size for e in entries) > MAX_EXPANDED_BYTES
                    or any(e.file_size > 100 * max(e.compress_size, 1) for e in entries)
                    or not {"[Content_Types].xml", "word/document.xml"}.issubset(
                        archive.namelist()
                    )
                ):
                    raise InvalidDocumentError("DOCX 结构无效或解压超过限额")
        except BadZipFile:
            raise InvalidDocumentError("DOCX 文件损坏") from None
    if suffix in {".html", ".htm"}:
        try:
            text = content.decode("utf-8-sig")
        except UnicodeError:
            raise InvalidDocumentError("HTML 必须使用 UTF-8 编码") from None
        if not re.search(
            r"<(?:html|body|h[1-6]|p|div|article|section|table|pre)\b", text, re.I
        ):
            raise InvalidDocumentError("HTML 文件没有可识别的文档标签")


def code_block(text: str, language: str = "") -> str:
    """使用长于正文的围栏，避免文档内容闭合结构标记。"""
    size = max((len(m.group()) for m in re.finditer(r"`+", text)), default=0)
    fence = "`" * max(3, size + 1)
    return f"{fence}{language}\n{text}\n{fence}"


def parse_pdf(content: bytes) -> str:
    """与上传解析共用页序、表格结构与字符偏移。"""
    from zhiju.file_rag.ocr import OcrOptions, parse_pdf_with_ocr

    return parse_pdf_with_ocr(content, OcrOptions()).text


def parse_docx(content: bytes) -> str:
    """按正文顺序保留标题、段落和表格；合并单元格重复值便于保持列对应。"""
    validate_format(content, ".docx")
    document = Document(BytesIO(content))
    with ZipFile(BytesIO(content)) as archive:
        numbering_xml = (
            archive.read("word/numbering.xml")
            if "word/numbering.xml" in archive.namelist()
            else b"<numbering/>"
        )
    if b"<!DOCTYPE" in numbering_xml or b"<!ENTITY" in numbering_xml:
        raise InvalidDocumentError("DOCX 不接受自定义 XML 实体")
    numbering = ElementTree.fromstring(numbering_xml)
    counters: dict[tuple[int, int], int] = {}
    parts: list[str] = []
    paragraph_number = table_number = 0
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            table_number += 1
            rows = [
                " | ".join(cell.text.replace("\n", " / ") for cell in row.cells)
                for row in block.rows
            ]
            if any(cell.tables for row in block.rows for cell in row.cells):
                raise InvalidDocumentError("DOCX 含嵌套表格，请转换或拆分后复核")
            parts.append(
                f"###### DOCX · 表格 {table_number}\n\n{code_block(chr(10).join(rows))}"
            )
        else:
            paragraph_number += 1
            if not block.text.strip():
                continue
            style = block.style.name if block.style is not None else ""
            heading = re.fullmatch(r"Heading ([1-6])", style or "")
            if heading:
                parts.append(
                    f"{'#' * int(heading[1])} {block.text} · 段落 {paragraph_number}"
                )
            else:
                parts.append(
                    f"###### DOCX · 段落 {paragraph_number}\n\n{code_block(list_prefix(block, numbering, counters) + block.text)}"
                )
    return "\n\n".join(parts)


class NativeHTMLParser(HTMLParser):
    """只读取本地 HTML 文本；不取图片、样式、iframe 或任何网络资源。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.buffer: list[str] = []
        self.hidden: list[str] = []
        self.pre = False
        self.heading = 0
        self.anchor = ""
        self.number = 0
        self.language = ""
        self.table = False
        self.cell_count = 0
        self.lists: list[tuple[str, int]] = []

    def flush(self) -> None:
        text = "".join(self.buffer)
        self.buffer = []
        if not text.strip():
            return
        self.number += 1
        location = f"HTML · 块 {self.number}" + (
            f" · 锚点 {self.anchor}" if self.anchor else ""
        )
        if self.heading:
            self.parts.append(f"{'#' * self.heading} {text.strip()} · {location}")
        else:
            self.parts.append(
                f"###### {location}\n\n{code_block(text, self.language if self.pre else '')}"
            )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "iframe", "object", "template", "noscript"}:
            self.hidden.append(tag)
        if self.hidden:
            return
        values = dict(attrs)
        if self.table and tag in {"ol", "ul", "li"}:
            raise InvalidDocumentError("HTML 表格内列表需先展开并复核")
        if tag in {"ol", "ul"}:
            self.flush()
            if "reversed" in values or values.get("type", "1") != "1":
                raise InvalidDocumentError("HTML 自定义列表编号需先转换并复核")
            self.lists.append((tag, int(values.get("start") or "1") - 1))
        if tag in {"td", "th"} and any(
            values.get(key, "1") != "1" for key in ("rowspan", "colspan")
        ):
            raise InvalidDocumentError("HTML 合并单元格需要先展开并复核")
        if tag == "table" and self.table:
            raise InvalidDocumentError("HTML 嵌套表格需要先拆分并复核")
        if self.table:
            if tag == "tr":
                self.buffer.append("\n")
                self.cell_count = 0
            elif tag in {"td", "th"}:
                if self.cell_count:
                    self.buffer.append(" | ")
                self.cell_count += 1
            elif tag == "br":
                self.buffer.append(" / ")
            return
        if tag in {
            "p",
            "div",
            "article",
            "section",
            "li",
            "pre",
            "table",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        }:
            self.flush()
            self.heading = int(tag[1]) if re.fullmatch("h[1-6]", tag) else 0
        if values.get("id") or values.get("name"):
            self.anchor = (values.get("id") or values.get("name") or "").replace(
                "\n", " "
            )[:200]
        if tag == "table":
            self.table = True
        if tag == "pre":
            self.pre = True
        if tag == "li" and self.lists:
            kind, count = self.lists[-1]
            explicit_value = values.get("value")
            count = int(explicit_value) if explicit_value else count + 1
            self.lists[-1] = (kind, count)
            self.buffer.append(
                "  " * (len(self.lists) - 1) + (f"{count}. " if kind == "ol" else "• ")
            )
        if tag == "code":
            match = re.search(r"(?:language|lang)-([\w+-]+)", values.get("class") or "")
            self.language = match[1] if match else ""
        if tag in {"br", "tr"}:
            self.buffer.append("\n")
        if tag in {"td", "th"} and self.buffer:
            self.buffer.append(" | ")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if self.table and tag != "table":
            return
        if tag == "table":
            self.table = False
        if tag in {"ol", "ul"} and self.lists:
            self.flush()
            self.lists.pop()
        if tag in {
            "p",
            "div",
            "article",
            "section",
            "li",
            "pre",
            "table",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        }:
            self.flush()
            self.heading = 0
            if tag == "pre":
                self.pre = False
                self.language = ""

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.buffer.append(data if self.pre else re.sub(r"\s+", " ", data))


def parse_html(content: bytes) -> str:
    parser = NativeHTMLParser()
    parser.feed(content.decode("utf-8-sig"))
    parser.close()
    parser.flush()
    return "\n\n".join(parser.parts)
