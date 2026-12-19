"""固定格式样例验证提取内容、真实定位和失败边界。"""

from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.storage import save_upload


def pdf_bytes(*pages: str) -> bytes:
    writer = PdfWriter()
    for text in pages:
        page = writer.add_blank_page(width=600, height=800)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


def docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("部署说明", level=1)
    document.add_paragraph("超时设置为 37 秒。")
    table = document.add_table(rows=2, cols=2)
    for cell, value in zip(
        [c for r in table.rows for c in r.cells],
        ["参数", "值", "retry", "4"],
        strict=True,
    ):
        cell.text = value
    document.add_paragraph("  print(37)", style="No Spacing")
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def test_pdf_upload_and_page_location(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    uid = uuid4()
    digest, _ = save_upload(
        tmp_path,
        uid,
        "guide.pdf",
        BytesIO(pdf_bytes("Timeout 37 seconds", "Retry 4 times")),
        100000,
    )
    text = parse_upload(tmp_path, uid, digest, 100000, "guide.pdf")
    assert "第 1 页" in text and "第 2 页" in text
    assert "Timeout 37 seconds" in text and "Retry 4 times" in text


def test_docx_order_and_table(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    uid = uuid4()
    digest, _ = save_upload(tmp_path, uid, "guide.docx", BytesIO(docx_bytes()), 100000)
    text = parse_upload(tmp_path, uid, digest, 100000, "guide.docx")
    assert text.index("部署说明") < text.index("37 秒") < text.index("retry")
    assert "段落 2" in text and "表格 1" in text and "参数" in text


def test_html_structure_code_anchor_and_no_scripts(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    content = b'<html><h1 id="deploy">Deployment</h1><script>SECRET</script><pre><code>  print(37)\n    return</code></pre><table><tr><th>retry</th><td>4</td></tr></table></html>'
    uid = uuid4()
    digest, _ = save_upload(tmp_path, uid, "guide.html", BytesIO(content), 100000)
    text = parse_upload(tmp_path, uid, digest, 100000, "guide.html")
    assert "deploy" in text and "Deployment" in text and "  print(37)" in text
    assert "SECRET" not in text and "retry" in text and "4" in text


@pytest.mark.parametrize(
    "filename,data",
    [
        ("fake.pdf", b"not pdf"),
        ("fake.docx", b"PKbroken"),
        ("fake.html", b"plain text"),
    ],
)
def test_fake_format_rejected(tmp_path: Path, filename: str, data: bytes) -> None:
    with pytest.raises(InvalidDocumentError):
        save_upload(tmp_path, uuid4(), filename, BytesIO(data), 100000)


def test_empty_pdf_fails(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    uid = uuid4()
    digest, _ = save_upload(tmp_path, uid, "scan.pdf", BytesIO(pdf_bytes("")), 100000)
    with pytest.raises(InvalidDocumentError, match="无文本|扫描"):
        parse_upload(tmp_path, uid, digest, 100000, "scan.pdf")


def test_docx_zip_bomb_rejected(tmp_path: Path) -> None:
    output = BytesIO()
    with ZipFile(output, "w", compression=8) as archive:
        archive.writestr("word/document.xml", b" " * 1000000)
    with pytest.raises(InvalidDocumentError):
        save_upload(tmp_path, uuid4(), "bomb.docx", BytesIO(output.getvalue()), 100000)


def test_pdf_encryption_and_mixed_scan_rejected(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    encrypted = PdfWriter()
    encrypted.add_blank_page(width=100, height=100)
    encrypted.encrypt("test-only")
    buffer = BytesIO()
    encrypted.write(buffer)
    for data, reason in [
        (buffer.getvalue(), "加密"),
        (pdf_bytes("Readable", ""), "第 2 页"),
    ]:
        uid = uuid4()
        digest, _ = save_upload(tmp_path, uid, "guide.pdf", BytesIO(data), 100000)
        with pytest.raises(InvalidDocumentError, match=reason):
            parse_upload(tmp_path, uid, digest, 100000, "guide.pdf")


def test_changed_source_and_timeout_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from unittest.mock import Mock

    from zhiju.file_rag.parsing import parse_upload

    uid = uuid4()
    digest, _ = save_upload(
        tmp_path, uid, "guide.pdf", BytesIO(pdf_bytes("Hello")), 100000
    )
    with pytest.raises(InvalidDocumentError, match="改变"):
        parse_upload(tmp_path, uid, "0" * 64, 100000, "guide.pdf")
    monkeypatch.setattr(
        subprocess, "run", Mock(side_effect=subprocess.TimeoutExpired("parser", 60))
    )
    with pytest.raises(InvalidDocumentError, match="超时"):
        parse_upload(tmp_path, uid, digest, 100000, "guide.pdf")


def test_pdf_page_limit(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    writer = PdfWriter()
    for _ in range(301):
        writer.add_blank_page(width=100, height=100)
    buffer = BytesIO()
    writer.write(buffer)
    uid = uuid4()
    digest, _ = save_upload(
        tmp_path, uid, "large.pdf", BytesIO(buffer.getvalue()), 1000000
    )
    with pytest.raises(InvalidDocumentError, match="300"):
        parse_upload(tmp_path, uid, digest, 1000000, "large.pdf")


def test_html_nested_paragraph_cells_and_anchor() -> None:
    from zhiju.file_rag.format_parsers import parse_html

    text = parse_html(
        b'<a id="retry"></a><table><tr><td><p>retry</p></td><td><p>4</p></td></tr></table>'
    )
    assert "retry | 4" in text and "锚点 retry" in text
    with pytest.raises(InvalidDocumentError, match="合并"):
        parse_html(b'<table><tr><td colspan="2">value</td></tr></table>')


def test_docx_heading_six_survives_location_marker() -> None:
    from zhiju.file_rag.splitting import split_text

    text = "###### Deep title · 段落 1\n\n###### DOCX · 段落 2\n\n```\nbody\n```"
    chunks = split_text(text, markdown=True, native_format=True)
    chunk = next(c for c in chunks if "body" in c.text)
    assert "Deep title · 段落 1" in chunk.title_path
    assert "DOCX · 段落 2" in chunk.title_path


def test_docx_numbered_and_bullet_lists() -> None:
    from docx import Document

    from zhiju.file_rag.format_parsers import parse_docx

    document = Document()
    document.add_paragraph("First", style="List Number")
    document.add_paragraph("Second", style="List Number")
    document.add_paragraph("Bullet", style="List Bullet")
    output = BytesIO()
    document.save(output)
    result = parse_docx(output.getvalue())
    assert "1. First" in result and "2. Second" in result and "• Bullet" in result


def test_pdf_mixed_rotated_text_is_not_dropped() -> None:
    from pypdf import PdfReader

    from zhiju.file_rag.format_parsers import parse_pdf

    reader = PdfReader(BytesIO(pdf_bytes("Normal header")))
    writer = PdfWriter()
    writer.add_page(reader.pages[0])
    page = writer.pages[0]
    stream = DecodedStreamObject()
    stream.set_data(
        b"BT /F1 12 Tf 50 700 Td (Normal header) Tj ET BT /F1 12 Tf 0 1 -1 0 300 100 Tm (Critical timeout 37 seconds) Tj ET"
    )
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    result = parse_pdf(output.getvalue())
    assert "Critical timeout 37 seconds" in result and "Normal header" in result


def test_html_ordered_list_keeps_start_and_depth() -> None:
    from zhiju.file_rag.format_parsers import parse_html

    result = parse_html(
        b'<ol start="3"><li>First<ul><li>Nested</li></ul></li><li>Second</li></ol>'
    )
    assert "3. First" in result and "4. Second" in result and "  • Nested" in result


def test_html_table_lists_require_explicit_conversion(tmp_path: Path) -> None:
    from zhiju.file_rag.parsing import parse_upload

    uid = uuid4()
    content = (
        b"<table><tr><td>retry</td><td><ul><li>4</li><li>5</li></ul></td></tr></table>"
    )
    digest, _ = save_upload(tmp_path, uid, "table.html", BytesIO(content), 100000)
    with pytest.raises(InvalidDocumentError, match="表格内列表"):
        parse_upload(tmp_path, uid, digest, 100000, "table.html")
