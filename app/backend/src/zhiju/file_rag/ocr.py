"""逐页本地 OCR；所有识别结果必须人工复核后才能建立索引。"""

import math
from importlib import import_module
from io import BytesIO
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.format_parsers import MAX_OUTPUT_CHARS, MAX_PDF_PAGES, code_block
from zhiju.file_rag.pdf_tables import PdfTable, native_page


class OcrOptions(BaseModel):
    enabled: bool = False
    model_dir: Path | None = None
    min_native_chars: int = Field(default=20, ge=1, le=1000)
    low_score: float = Field(default=0.85, ge=0, le=1)
    force: bool = False


class OcrPage(BaseModel):
    page: int
    text: str
    min_score: float | None = None
    warnings: list[str] = Field(default_factory=list)


class ParsedDocument(BaseModel):
    text: str
    pages: list[OcrPage] = Field(default_factory=list)
    tables: list[PdfTable] = Field(default_factory=list)
    parser_version: str = "native-ocr-v1"

    @property
    def needs_review(self) -> bool:
        return bool(self.pages)


def recognize_page(content: bytes, page: int, options: OcrOptions) -> OcrPage:
    """只读显式模型目录，渲染前限制像素，绝不在任务中下载权重。"""
    names = {
        "Det": "PP-OCRv6_det_small.onnx",
        "Cls": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "Rec": "PP-OCRv6_rec_small.onnx",
    }
    if options.model_dir is None or any(
        not (options.model_dir / name).is_file() for name in names.values()
    ):
        raise InvalidDocumentError("OCR 模型缺失，请配置本地模型目录")
    try:
        pdfium = import_module("pypdfium2")
        RapidOCR = import_module("rapidocr").RapidOCR
        RapidOCROutput = import_module("rapidocr.utils.output").RapidOCROutput
    except ImportError:
        raise InvalidDocumentError("OCR 依赖未安装") from None
    params: dict[str, Any] = {
        f"{key}.model_path": str(options.model_dir / name)
        for key, name in names.items()
    }
    params.update(
        {
            "Global.text_score": 0.0,
            "Global.log_level": "critical",
            "EngineConfig.onnxruntime.intra_op_num_threads": 2,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
    )
    # 第三方对象没有完整类型；动态边界限定在本函数，并校验其输出。
    engine = RapidOCR(params=params)
    with pdfium.PdfDocument(content) as document:
        pdf_page = document[page - 1]
        try:
            width, height = pdf_page.get_size()
            if (
                not all(math.isfinite(value) and value > 0 for value in (width, height))
                or math.ceil(width * 2) * math.ceil(height * 2) > 16_000_000
            ):
                raise InvalidDocumentError(f"第 {page} 页渲染尺寸超限")
            bitmap = pdf_page.render(scale=2)
            try:
                result = engine(bitmap.to_pil())
            finally:
                bitmap.close()
        finally:
            pdf_page.close()
    if not isinstance(result, RapidOCROutput):
        raise InvalidDocumentError("OCR 返回结果结构无效")
    texts = result.txts
    scores = result.scores
    if texts is None or len(texts) == 0:
        return OcrPage(
            page=page, text="", warnings=["无可识别文字，请核对是否空白或图表页"]
        )
    if (
        scores is None
        or len(scores) != len(texts)
        or any(not isinstance(text, str) for text in texts)
    ):
        raise InvalidDocumentError("OCR 返回结果结构无效")
    values = [float(score) for score in scores]
    if any(not math.isfinite(score) or not 0 <= score <= 1 for score in values):
        raise InvalidDocumentError("OCR 返回置信分数无效")
    minimum = min(values)
    return OcrPage(
        page=page,
        text="\n".join(texts),
        min_score=minimum,
        warnings=["存在低置信度文字，请逐项核对"]
        if minimum < options.low_score
        else [],
    )


def has_large_image(content: bytes, page_number: int) -> bool:
    """扫描页可能有可提取页眉；检查图片占页面积，不将页眉当完整正文。"""
    try:
        pdfium = import_module("pypdfium2")
    except ImportError:
        raise InvalidDocumentError("OCR 依赖未安装") from None
    with pdfium.PdfDocument(content) as document:
        page = document[page_number - 1]
        try:
            width, height = page.get_size()
            if width <= 0 or height <= 0:
                raise InvalidDocumentError("PDF 页面尺寸无效")
            for index, image in enumerate(
                page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])
            ):
                if index >= 10000:
                    raise InvalidDocumentError("PDF 图片对象数量超限")
                left, bottom, right, top = image.get_bounds()
                area = max(0, min(width, right) - max(0, left)) * max(
                    0, min(height, top) - max(0, bottom)
                )
                if area >= width * height * 0.25:
                    return True
            return False
        finally:
            page.close()


def parse_pdf_with_ocr(content: bytes, options: OcrOptions) -> ParsedDocument:
    """保持原页序与定位；稀少文本触发整页 OCR，不丢弃原生提取结果。"""
    if options.force and not options.enabled:
        raise InvalidDocumentError("强制识别需要启用 OCR")
    try:
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise InvalidDocumentError("加密 PDF 不受支持，请提供未加密副本")
        if not 0 < len(reader.pages) <= MAX_PDF_PAGES:
            raise InvalidDocumentError("PDF 页数必须为 1～300")
        parts: list[str] = []
        reports: list[OcrPage] = []
        tables: list[PdfTable] = []
        header: PdfTable | None = None
        total = 0
        for number, page in enumerate(reader.pages, 1):
            native, grids, native_chars = native_page(
                page, number, header, tables[-1].number + 1 if tables else 1
            )
            if not grids or grids[-1].y[-1] <= float(page.mediabox.height) * 0.75:
                header = None
            elif grids[-1].header_page == number:
                header = grids[-1]
            text = native
            sparse = native_chars < options.min_native_chars
            if (
                options.enabled
                and not sparse
                and "/XObject" in page.get("/Resources", {})
            ):
                sparse = has_large_image(content, number)
            # 图片覆盖也触发整页补查，避免原生页眉掩盖扫描正文。
            if not native.strip() or (options.enabled and (sparse or options.force)):
                if not options.enabled:
                    raise InvalidDocumentError(f"第 {number} 页无文本，需要启用 OCR")
                report = recognize_page(content, number, options)
                reports.append(report)
                text = report.text
                if native.strip():
                    text += "\n\n[原生提取，供交叉核对]\n" + native
                if not text.strip():
                    text = "[本页无可识别文字，需对照原件复核]"
            part = f"# PDF · 第 {number} 页\n\n{code_block(text)}"
            if grids:
                # 跨页分隔符、变长代码围栏及 OCR 前缀都计入与引用相同的文档偏移。
                start = total + part.rindex(native)
                for grid in grids:
                    for cell in grid.cells:
                        cell.start_offset += start
                        cell.end_offset += start
                tables.extend(grids)
            parts.append(part)
            total += len(part) + 2
            if total - 2 > MAX_OUTPUT_CHARS:
                raise InvalidDocumentError("提取文本超过字符限额")
        return ParsedDocument(
            text="\n\n".join(parts),
            pages=reports,
            tables=tables,
            parser_version="native-ocr-v2",
        )
    except PdfReadError, ValueError, KeyError, TypeError, NotImplementedError:
        raise InvalidDocumentError("PDF 损坏或包含不支持的文本编码") from None
