"""UUID 原件存储，永不将用户文件名拼接到磁盘路径。"""

import codecs
import hashlib
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from zhiju.core.errors import InvalidDocumentError


def source_path(data_root: Path, upload_id: UUID) -> Path:
    """原件路径只由受控 UUID 决定。"""
    root = (data_root / "files").resolve()
    path = root / f"{upload_id}.bin"
    if path.resolve().parent != root or path.is_symlink():
        raise InvalidDocumentError("原件路径不安全")
    return path


def save_upload(
    data_root: Path, upload_id: UUID, filename: str, stream: BinaryIO, max_bytes: int
) -> tuple[str, int]:
    """有界复制原件并计算摘要；失败只清理本调用创建的文件。"""
    if (
        not filename
        or len(filename) > 255
        or any(char in filename for char in "/\\:")
        or not filename.isprintable()
        or Path(filename).suffix.lower()
        not in {".txt", ".md", ".markdown", ".pdf", ".docx", ".html", ".htm"}
    ):
        raise InvalidDocumentError("仅接受名称安全的 TXT/Markdown/PDF/DOCX/HTML 文件")
    path = source_path(data_root, upload_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = Path(filename).suffix.lower() in {".pdf", ".docx"}
    decoder = codecs.getincrementaldecoder("utf-8-sig")("strict")
    digest = hashlib.sha256()
    size = 0
    has_text = False
    # xb 保证不覆盖已有文件；创建失败时不能删除他人的原件。
    output = path.open("xb")
    try:
        with output:
            while chunk := stream.read(65536):
                size += len(chunk)
                if size > max_bytes:
                    raise InvalidDocumentError("文件超过大小限制")
                text = "binary" if binary else decoder.decode(chunk)
                if any(ord(char) < 32 and char not in "\r\n\t" for char in text):
                    raise InvalidDocumentError("文件包含非文本控制字符")
                has_text = has_text or bool(text.strip())
                digest.update(chunk)
                output.write(chunk)
            tail = "" if binary else decoder.decode(b"", final=True)
            has_text = has_text or bool(tail.strip())
            if not has_text or size == 0:
                raise InvalidDocumentError("文件为空或只有空白")
        if Path(filename).suffix.lower() in {".pdf", ".docx", ".html", ".htm"}:
            from zhiju.file_rag.format_parsers import validate_format

            validate_format(path.read_bytes(), Path(filename).suffix.lower())
    except UnicodeDecodeError:
        path.unlink(missing_ok=True)
        raise InvalidDocumentError("文件必须是有效 UTF-8 文本") from None
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return digest.hexdigest(), size


def read_text(
    data_root: Path, upload_id: UUID, expected_hash: str, max_bytes: int
) -> str:
    """处理前复核不可变原件，避免审批内容与实际解析内容不一致。"""
    with source_path(data_root, upload_id).open("rb") as source:
        content = source.read(max_bytes + 1)
    if len(content) > max_bytes or hashlib.sha256(content).hexdigest() != expected_hash:
        raise InvalidDocumentError("原件内容已改变或超过限制")
    return content.decode("utf-8-sig")
