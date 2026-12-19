"""静态网页提取与登录页检测；不执行脚本或获取页面子资源。"""

import re
from html import escape
from html.parser import HTMLParser

from pydantic import BaseModel

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.format_parsers import parse_html


class WebPage(BaseModel):
    title: str
    text: str
    version: str | None = None


class PageInspector(HTMLParser):
    """收集页面标题/版本和主体HTML；主区域不可得时由现有解析器回退。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.hidden: list[str] = []
        self.title = ""
        self.in_title = False
        self.login = False
        self.version: str | None = None
        self.depth = 0
        self.main_depth: int | None = None
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "iframe", "object", "template", "noscript"}:
            self.hidden.append(tag)
        if self.hidden:
            return
        values = dict(attrs)
        if tag == "title":
            self.in_title = True
        if tag == "input" and (values.get("type") or "").lower() == "password":
            self.login = True
        if tag == "meta" and (values.get("name") or "").lower() in {
            "version",
            "doc-version",
        }:
            self.version = (values.get("content") or "")[:100] or None
        void = tag in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }
        if (
            tag == "main"
            or values.get("role") == "main"
            or (tag == "article" and self.main_depth is None and not self.parts)
        ):
            if self.main_depth is None:
                self.main_depth = self.depth
        if self.main_depth is not None:
            start_tag = self.get_starttag_text()
            if start_tag is None:
                raise InvalidDocumentError("网页标签结构无效")
            self.parts.append(start_tag)
        if not void:
            self.depth += 1

    def handle_endtag(self, tag: str) -> None:
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.pop()
            return
        if tag in {
            "area",
            "base",
            "br",
            "col",
            "embed",
            "hr",
            "img",
            "input",
            "link",
            "meta",
            "param",
            "source",
            "track",
            "wbr",
        }:
            return
        if tag == "title":
            self.in_title = False
        self.depth = max(0, self.depth - 1)
        if self.main_depth is not None:
            self.parts.append(f"</{tag}>")
            if self.depth <= self.main_depth:
                self.main_depth = None

    def handle_data(self, data: str) -> None:
        if self.hidden:
            return
        if self.in_title:
            self.title += data
        if self.main_depth is not None:
            self.parts.append(escape(data))


def extract_web_page(html: str) -> WebPage:
    """优先主体区域，保留原有标题/代码/表格定位；登录页拒绝成为快照。"""
    inspector = PageInspector()
    inspector.feed(html)
    inspector.close()
    title = re.sub(r"\s+", " ", inspector.title).strip()[:255]
    if inspector.login or re.match(
        r"^(?:sign[ -]?in|log[ -]?in|登录)(?:\b|页面|$)", title, re.I
    ):
        raise InvalidDocumentError("登录页面不支持导入，请提供公开文档页面")
    selected = "".join(inspector.parts) or html
    try:
        text = parse_html(selected.encode("utf-8"))
    except ValueError, UnicodeError:
        raise InvalidDocumentError("网页文本或结构无法解析") from None
    if not text.strip():
        raise InvalidDocumentError("网页没有可提取的静态正文，可能需要登录或脚本渲染")
    return WebPage(title=title or "网页快照", text=text, version=inspector.version)
