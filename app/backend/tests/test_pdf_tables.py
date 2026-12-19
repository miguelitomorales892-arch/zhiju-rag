"""构造带真实绘图指令的 PDF，验证网格、跨页列及引用原文偏移。"""

import json
from dataclasses import replace
from io import BytesIO

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject
from test_chat_service import hit
from test_format_parsing import pdf_bytes

from zhiju.chat.context import INTERLEAVED_DOCUMENT_ORDER, _same_table, prepare_context
from zhiju.chat.table_evidence import _format_rows, _labels, _selected_rows
from zhiju.file_rag.ocr import OcrOptions, parse_pdf_with_ocr
from zhiju.settings import Settings


def ruled_pdf(*, shift: int = 0) -> bytes:
    """首张表的表头横跨两列，左下角跨两行，续页两列合并。"""
    writer = PdfWriter()
    reader = PdfReader(BytesIO(pdf_bytes("", "")))
    grids = [
        """q 1 0 0 1 30 40 cm
        0 0 300 120 re S
        100 0 m 100 120 l 200 0 m 200 80 l S
        0 80 m 300 80 l 100 40 m 300 40 l S
        BT /F1 12 Tf 5 100 Td (timeout) Tj ET
        BT /F1 12 Tf 105 100 Td (values) Tj ET
        BT /F1 12 Tf 5 50 Td (alpha) Tj ET
        BT /F1 12 Tf 105 60 Td (37) Tj ET
        BT /F1 12 Tf 205 65 Td (10) Tj 0 -15 Td (20) Tj ET
        BT /F1 12 Tf 105 20 Td (15) Tj ET Q""",
        f"""q 1 0 0 1 {30 + shift} 660 cm
        0 0 300 80 re S
        100 0 m 100 80 l 0 40 m 300 40 l S
        BT /F1 12 Tf 5 60 Td (beta) Tj ET
        BT /F1 12 Tf 105 60 Td (41) Tj ET
        BT /F1 12 Tf 5 20 Td (gamma) Tj ET Q""",
    ]
    for page, operators in zip(reader.pages, grids, strict=True):
        target = writer.add_page(page)
        stream = DecodedStreamObject()
        stream.set_data(operators.encode())
        target[NameObject("/Contents")] = writer._add_object(stream)
    data = BytesIO()
    writer.write(data)
    return data.getvalue()


def test_pdf_grid_maps_real_spans_to_source() -> None:
    parsed = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    first, second = parsed.tables
    assert first.x == [30, 130, 230, 330] and first.y == [640, 680, 720, 760]
    assert first.cells[1].column_span == first.cells[2].row_span == 2
    assert second.x == [30, 130, 330] and second.header_columns == [0, 1, 3]
    assert (second.page, second.header_page, second.number) == (2, 1, first.number)
    assert [
        parsed.text[c.start_offset : c.end_offset]
        for t in parsed.tables
        for c in t.cells
    ] == [
        "timeout",
        "values",
        "alpha",
        "37",
        "10 20",
        "15",
        "",
        "beta",
        "41",
        "gamma",
        "",
    ]
    assert "|↑|15||" in parsed.text and "|beta|41|←|" in parsed.text
    assert _same_table(*parsed.text.split("# PDF · 第 2 页"))


def test_pdf_different_columns_start_a_new_table() -> None:
    parsed = parse_pdf_with_ocr(ruled_pdf(shift=20), OcrOptions())
    assert [(t.number, t.header_page) for t in parsed.tables] == [(1, 1), (2, 2)]
    assert not _same_table(*parsed.text.split("# PDF · 第 2 页"))


def test_table_context_links_only_visible_cells_across_pages() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    offset = doc.text.index("# PDF · 第 2 页")
    top = replace(
        hit(),
        document_type="pdf",
        filename="metrics.pdf",
        text=doc.text[:offset],
        start_offset=0,
        end_offset=offset,
        title_path=["PDF · 第 1 页"],
    )
    bottom = replace(
        top,
        chunk_id=hit().chunk_id,
        text=doc.text[offset:],
        start_offset=offset,
        end_offset=len(doc.text),
        title_path=["PDF · 第 2 页"],
    )
    tables = {top.upload_id: doc.tables}
    context = prepare_context(
        [bottom],
        "beta 的值？",
        Settings(_env_file=None),
        pdf_neighbours=[top],
        pdf_tables=tables,
    )
    body = json.loads(str(context.messages[-1].content))
    assert body["table_rows"] == ["[E1][E2] · timeout=beta · values=41"]
    for citation in context.citations:
        assert citation.text == doc.text[citation.start_offset : citation.end_offset]
    other = replace(top, generation_id=hit().generation_id)
    missing = prepare_context(
        [bottom],
        "beta 的值？",
        Settings(_env_file=None),
        pdf_neighbours=[other],
        pdf_tables=tables,
    )
    assert "table_rows" not in json.loads(str(missing.messages[-1].content))


def test_table_hints_drop_before_clipped_or_unrelated_rows() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    piece = replace(
        hit(),
        document_type="pdf",
        filename="metrics.pdf",
        text=doc.text,
        start_offset=0,
        end_offset=len(doc.text),
    )
    for query, limit in [("alpha", 128), ("alphabeta", 4096)]:
        context = prepare_context(
            [piece],
            query,
            Settings(_env_file=None, context_max_tokens=limit),
            pdf_tables={piece.upload_id: doc.tables},
        )
        assert not context.diagnostics["table_row_count"]


def test_table_comparison_keeps_both_versions_and_effective_clause() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    split = doc.text.index("# PDF · 第 2 页")
    pages = []
    tables = {}
    for name in ("设备 2028年2月8日", "设备 v3", "修订说明"):
        top = replace(
            hit(),
            document_type="pdf",
            filename=name + ".pdf",
            text=doc.text[:split],
            start_offset=0,
            end_offset=split,
            title_path=["第 1 页"],
        )
        bottom = replace(
            top,
            chunk_id=hit().chunk_id,
            text=doc.text[split:],
            start_offset=split,
            end_offset=len(doc.text),
            title_path=["第 2 页"],
        )
        tables[top.upload_id] = doc.tables
        pages.extend([top, bottom])
    clause = replace(
        pages[-1],
        chunk_id=hit().chunk_id,
        title_path=["第 6 页"],
        text="本版自 2028年 2月 9日起执行。",
        start_offset=900,
        end_offset=919,
    )
    context = prepare_context(
        pages,
        "比较 v3 和 2028-02-09 版本的 beta",
        Settings(_env_file=None),
        pdf_tables=tables,
        pdf_neighbours=[clause],
    )
    assert [c.chunk_id for c in context.citations] == [
        h.chunk_id for h in [*pages[2:], clause]
    ]
    body = json.loads(str(context.messages[-1].content))
    assert [row.split(" · ")[0] for row in body["table_rows"]] == [
        "[E1][E2]",
        "[E3][E4]",
    ]


def test_multirow_hint_shares_labels_and_keeps_empty_cells() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    page = replace(
        hit(),
        document_type="pdf",
        filename="metrics.pdf",
        text=doc.text,
        start_offset=0,
        end_offset=len(doc.text),
    )
    context = prepare_context(
        [page],
        "alpha 两项",
        Settings(_env_file=None),
        pdf_tables={page.upload_id: doc.tables},
    )
    body = json.loads(str(context.messages[-1].content))
    assert body["table_rows"] == [
        "[E1] · timeout | values | values\nalpha | 37 | 10 20\nalpha | 15 | ∅"
    ]


def test_row_hint_keeps_the_named_subgroup_and_other_requested_groups() -> None:
    rows = [["流量包", "A1", "12"], ["流量包", "B3", "14"], ["月租", "C", "18"]]
    assert _selected_rows(rows, "流量包 b3 与月租") == rows[1:]
    assert _selected_rows(rows, "流量包") == rows[:2]


def test_table_uses_shared_value_columns_including_text_and_empty_values() -> None:
    rows = [
        ["存储", "A1", "不限", "12"],
        ["存储", "B3", "10", "14"],
        ["存储", "C2", "不限", ""],
    ]
    assert _selected_rows(rows, "c2 是否不限？") == rows[2:]
    assert _selected_rows(rows, "不限") == []


def test_grouped_columns_keep_units_and_source_pair() -> None:
    labels = _labels(
        [["型号", "上行", "上行", "下行"], ["型号", "均值", "速率 MB/s", "均值"]]
    )
    hint = _format_rows("[E1][E3]", labels, [["X", "2", "5", "4"]], 1200)
    assert hint == "[E1][E3] · 型号=X · 上行（均值=2 · 速率 MB/s=5） · 下行（均值=4）"


def test_table_keeps_same_version_condition_before_similar_pages() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    split = doc.text.index("# PDF · 第 2 页")
    header = replace(
        hit(doc.text[:split]),
        filename="接口 v4.pdf",
        title_path=["第 1 页"],
        document_type="pdf",
    )
    bottom = replace(
        header,
        chunk_id=hit().chunk_id,
        text=doc.text[split:],
        start_offset=split,
        end_offset=len(doc.text),
        title_path=["第 2 页"],
    )
    note = "离线模式下，表中时限按两倍计。"
    clause = replace(
        header,
        chunk_id=hit().chunk_id,
        text=note,
        title_path=["第 3 页"],
        start_offset=len(doc.text),
        end_offset=len(doc.text) + len(note),
    )
    others = [hit("离线模式旧定义 " + str(i)) for i in range(4)]
    context = prepare_context(
        [bottom, *others],
        "v4 离线模式如何计算 beta 时限？",
        Settings(_env_file=None),
        pdf_tables={header.upload_id: doc.tables},
        pdf_neighbours=[header, clause],
        candidate_order_strategy=INTERLEAVED_DOCUMENT_ORDER,
    )
    assert [c.chunk_id for c in context.citations[:3]] == [
        header.chunk_id,
        bottom.chunk_id,
        clause.chunk_id,
    ]
    assert context.citations[2].text == note


def test_table_column_mentions_do_not_replace_the_applicable_clause() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    table = replace(
        hit(doc.text),
        document_type="pdf",
        filename="service v2.pdf",
        title_path=["第 1 页"],
    )
    note = "timeout 仅在首次连接时生效。"
    clause = replace(
        table,
        chunk_id=hit().chunk_id,
        text=note,
        title_path=["第 3 页"],
        start_offset=len(doc.text),
        end_offset=len(doc.text) + len(note),
    )
    context = prepare_context(
        [table, *[hit("旧配置 " + str(i)) for i in range(5)]],
        "v2 的 beta timeout 是多少？有附加限制吗？",
        Settings(_env_file=None),
        pdf_tables={table.upload_id: doc.tables},
        pdf_neighbours=[clause],
    )
    assert context.citations[1].text == note


def test_named_version_pairs_terms_without_a_literal_row_name() -> None:
    current = replace(
        hit("这里有启用条件。"),
        document_type="pdf",
        filename="设备 v4.pdf",
        title_path=["第 1 页"],
    )
    note = "远程模式需要额外授权。"
    clause = replace(
        current,
        chunk_id=hit().chunk_id,
        text=note,
        title_path=["第 2 页"],
        start_offset=20,
        end_offset=20 + len(note),
    )
    other = replace(hit("启用远程模式"), document_type="pdf", filename="设备 v3.pdf")
    context = prepare_context(
        [other, current],
        "v4 中启用远程模式的条件？",
        Settings(_env_file=None),
        pdf_neighbours=[clause],
    )
    assert [c.text for c in context.citations[:2]] == [current.text, note]


def test_matching_date_alone_cannot_displace_a_table_continuation() -> None:
    doc = parse_pdf_with_ocr(ruled_pdf(), OcrOptions())
    offset = doc.text.index("# PDF · 第 2 页")
    top = replace(
        hit(doc.text[:offset]),
        document_type="pdf",
        filename="设备 2028年2月.pdf",
        title_path=["第 1 页"],
    )
    bottom = replace(
        top,
        chunk_id=hit().chunk_id,
        title_path=["第 2 页"],
        text=doc.text[offset:],
        start_offset=offset,
        end_offset=len(doc.text),
    )
    unrelated = replace(
        hit("2028年2月更新。"),
        document_type="pdf",
        filename="维护日历.pdf",
    )
    context = prepare_context(
        [top, unrelated],
        "2028年2月的设备表里 alpha 与 beta 的值是多少？",
        Settings(_env_file=None),
        pdf_neighbours=[bottom],
        pdf_tables={top.upload_id: doc.tables},
    )
    assert [c.chunk_id for c in context.citations[:2]] == [
        top.chunk_id,
        bottom.chunk_id,
    ]
