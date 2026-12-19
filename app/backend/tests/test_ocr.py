from pathlib import Path

import pytest
from test_format_parsing import pdf_bytes

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.ocr import OcrOptions, OcrPage, parse_pdf_with_ocr


def test_native_pdf_does_not_load_ocr(tmp_path: Path) -> None:
    result = parse_pdf_with_ocr(pdf_bytes("Native timeout is 37 seconds"), OcrOptions())
    assert "37" in result.text
    assert result.pages == []


def test_mixed_pdf_preserves_pages_and_requires_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    def recognize(content: bytes, page: int, options: OcrOptions) -> OcrPage:
        calls.append(page)
        return OcrPage(
            page=page, text="重试 4 次", min_score=0.4, warnings=["低置信度"]
        )

    monkeypatch.setattr("zhiju.file_rag.ocr.recognize_page", recognize)
    result = parse_pdf_with_ocr(
        pdf_bytes("Native timeout is 37 seconds", ""), OcrOptions(enabled=True)
    )
    assert calls == [2]
    assert "第 1 页" in result.text and "第 2 页" in result.text
    assert "重试 4 次" in result.text
    assert result.needs_review and result.pages[0].warnings


def test_sparse_page_and_empty_result_are_reviewed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "zhiju.file_rag.ocr.recognize_page",
        lambda content, page, options: OcrPage(
            page=page, text="", warnings=["无可识别文字"]
        ),
    )
    result = parse_pdf_with_ocr(pdf_bytes("1"), OcrOptions(enabled=True))
    assert result.needs_review and result.pages[0].page == 1
    assert "第 1 页" in result.text and "1" in result.text


def test_disabled_ocr_and_missing_models_fail() -> None:
    with pytest.raises(InvalidDocumentError, match="OCR"):
        parse_pdf_with_ocr(pdf_bytes(""), OcrOptions())
    with pytest.raises(InvalidDocumentError, match="模型"):
        parse_pdf_with_ocr(pdf_bytes(""), OcrOptions(enabled=True))


@pytest.mark.parametrize("name", ["chinese", "english", "bilingual", "blank"])
def test_real_ocr_fixed_samples(name: str) -> None:
    import os

    model_dir = os.environ.get("ZHIJU_TEST_OCR_MODELS")
    if not model_dir:
        pytest.skip("真实 OCR 需显式本地模型目录")
    content = (
        Path(__file__).parent / "fixtures" / "ocr" / (name + ".pdf")
    ).read_bytes()
    result = parse_pdf_with_ocr(
        content, OcrOptions(enabled=True, model_dir=Path(model_dir))
    )
    assert result.needs_review
    if name == "blank":
        assert result.pages[0].warnings and result.pages[0].min_score is None
    else:
        assert all(value in result.text for value in ("37", "4", "8080"))
    if name == "bilingual":
        assert [page.page for page in result.pages] == [1, 2]


def test_ocr_task_deadline_allows_parser_cleanup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib

    monkeypatch.setenv("REDIS_PASSWORD", "test-only")
    worker = importlib.import_module("zhiju.tasks.worker")
    task = worker.celery_app.tasks["zhiju.process_document"]
    assert task.soft_time_limit == 320
    assert task.time_limit == 330


def test_forced_ocr_cannot_silently_fall_back_when_disabled() -> None:
    with pytest.raises(InvalidDocumentError, match="OCR"):
        parse_pdf_with_ocr(
            pdf_bytes("Native timeout is 37 seconds"), OcrOptions(force=True)
        )


def test_invalid_child_output_becomes_parse_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from subprocess import CompletedProcess
    from uuid import uuid4

    from zhiju.file_rag.parsing import parse_document

    monkeypatch.setattr(
        "zhiju.file_rag.parsing.subprocess.run",
        lambda *args, **kwargs: CompletedProcess([], 0, b"invalid output", b""),
    )
    with pytest.raises(InvalidDocumentError, match="结果"):
        parse_document(tmp_path, uuid4(), "0" * 64, 1000, "scan.pdf")


def test_page_header_cannot_hide_scanned_body(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter

    pytest.importorskip("pypdfium2")
    writer = PdfWriter(clone_from=Path(__file__).parent / "fixtures/ocr/english.pdf")
    scanned = writer.pages[0]
    scanned.merge_page(
        PdfReader(BytesIO(pdf_bytes("Product Operations Manual v2.0"))).pages[0]
    )
    output = BytesIO()
    writer.write(output)
    monkeypatch.setattr(
        "zhiju.file_rag.ocr.recognize_page",
        lambda content, page, options: OcrPage(
            page=page, text="Connection timeout: 37 seconds"
        ),
    )
    result = parse_pdf_with_ocr(output.getvalue(), OcrOptions(enabled=True))
    assert result.needs_review and "37 seconds" in result.text


@pytest.mark.parametrize("name", ["mixed", "table_code", "low_quality"])
def test_real_ocr_mixed_and_degraded_samples(name: str) -> None:
    import os

    model_dir = os.environ.get("ZHIJU_TEST_OCR_MODELS")
    if not model_dir:
        pytest.skip("真实 OCR 需显式本地模型目录")
    content = (
        Path(__file__).parent / "fixtures" / "ocr" / (name + ".pdf")
    ).read_bytes()
    result = parse_pdf_with_ocr(
        content, OcrOptions(enabled=True, model_dir=Path(model_dir))
    )
    assert result.needs_review
    if name == "mixed":
        assert [page.page for page in result.pages] == [2]
        assert "Native page" in result.text and "37" in result.text
    if name == "table_code":
        assert "37" in result.text and "retry" in result.text
    if name == "low_quality":
        assert result.pages[0].warnings


def test_oversized_page_is_rejected_before_rendering() -> None:
    import os
    from io import BytesIO

    from pypdf import PdfWriter

    model_dir = os.environ.get("ZHIJU_TEST_OCR_MODELS")
    if not model_dir:
        pytest.skip("真实 OCR 需显式本地模型目录")
    writer = PdfWriter()
    writer.add_blank_page(width=10000, height=10000)
    output = BytesIO()
    writer.write(output)
    with pytest.raises(InvalidDocumentError, match="尺寸超限"):
        parse_pdf_with_ocr(
            output.getvalue(), OcrOptions(enabled=True, model_dir=Path(model_dir))
        )
