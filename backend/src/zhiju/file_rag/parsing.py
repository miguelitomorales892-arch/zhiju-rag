"""有时间/内存边界的原件解析；复杂解析隔离在可终止子进程中。"""

import hashlib
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

from pydantic import ValidationError

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.ocr import OcrOptions, ParsedDocument, parse_pdf_with_ocr
from zhiju.file_rag.storage import read_text, source_path


def parse_upload(
    data_root: Path, upload_id: UUID, expected_hash: str, max_bytes: int, filename: str
) -> str:
    """兼容原生提取调用；OCR 元数据由 parse_document 返回。"""
    return parse_document(data_root, upload_id, expected_hash, max_bytes, filename).text


def parse_document(
    data_root: Path,
    upload_id: UUID,
    expected_hash: str,
    max_bytes: int,
    filename: str,
    options: OcrOptions | None = None,
) -> ParsedDocument:
    """隔离解析并校验结构化结果；OCR 最长 300 秒，其余 60 秒。"""
    options = options or OcrOptions()
    suffix = Path(filename).suffix.lower()
    if suffix in {".txt", ".md", ".markdown"}:
        return ParsedDocument(
            text=read_text(data_root, upload_id, expected_hash, max_bytes)
        )
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "zhiju.file_rag.parsing",
                str(source_path(data_root, upload_id)),
                expected_hash,
                str(max_bytes),
                suffix,
                options.model_dump_json(),
            ],
            capture_output=True,
            timeout=300 if options.enabled else 60,
            env={**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "2"},
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise InvalidDocumentError("解析超时，请拆分文档后重试") from None
    text = result.stdout.decode("utf-8", errors="replace")
    if result.returncode:
        raise InvalidDocumentError(
            text if text.startswith("解析失败：") else "解析进程异常或资源超限"
        )
    if not text.strip():
        raise InvalidDocumentError("没有可提取的原生文本")
    try:
        return ParsedDocument.model_validate_json(text)
    except ValidationError:
        raise InvalidDocumentError("解析结果结构无效") from None


def main() -> None:
    """子进程只接受内部路径；不向 stdout/stderr 输出异常详情。"""
    options = OcrOptions.model_validate_json(sys.argv[5])
    if sys.platform == "linux":
        import resource

        memory = (3072 if options.enabled else 768) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
        cpu = 280 if options.enabled else 50
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    try:
        from zhiju.file_rag.format_parsers import (
            MAX_OUTPUT_CHARS,
            parse_docx,
            parse_html,
            parse_pdf,
            validate_format,
        )

        path, expected_hash, limit, suffix = sys.argv[1:5]
        with Path(path).open("rb") as stream:
            content = stream.read(int(limit) + 1)
        if (
            len(content) > int(limit)
            or hashlib.sha256(content).hexdigest() != expected_hash
        ):
            raise InvalidDocumentError("原件内容已改变或超过限制")
        validate_format(content, suffix)
        parser = {
            ".pdf": parse_pdf,
            ".docx": parse_docx,
            ".html": parse_html,
            ".htm": parse_html,
        }[suffix]
        result = (
            parse_pdf_with_ocr(content, options)
            if suffix == ".pdf"
            else ParsedDocument(text=parser(content))
        )
        text = result.text
        if not text.strip() or len(text) > MAX_OUTPUT_CHARS:
            raise InvalidDocumentError("提取结果为空或超过 200 万字符限制")
        sys.stdout.buffer.write(result.model_dump_json().encode("utf-8"))
    except Exception as error:
        message = (
            str(error)
            if isinstance(error, InvalidDocumentError)
            else "文件损坏、不支持或资源超限"
        )
        sys.stdout.buffer.write(("解析失败：" + message).encode("utf-8"))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
