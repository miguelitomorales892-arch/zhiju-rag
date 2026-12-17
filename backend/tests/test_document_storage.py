"""原件存储边界：路径、格式、大小和逐字保留。"""

from io import BytesIO
from pathlib import Path
from uuid import uuid4

import pytest

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.storage import save_upload, source_path


def test_store_utf8_text_preserves_bytes(tmp_path: Path) -> None:
    content = "# 标题\n\n```python\n  print('好')\n```\n".encode()
    item_id = uuid4()
    digest, size = save_upload(tmp_path, item_id, "manual.md", BytesIO(content), 1024)
    assert size == len(content) and len(digest) == 64
    assert source_path(tmp_path, item_id).read_bytes() == content


@pytest.mark.parametrize(
    "filename",
    ["../secret.txt", "a/b.md", "a\\b.txt", "C:secret.txt", "bad.pdf", "bad\x00.txt"],
)
def test_invalid_filename_creates_no_file(tmp_path: Path, filename: str) -> None:
    with pytest.raises(InvalidDocumentError):
        save_upload(tmp_path, uuid4(), filename, BytesIO(b"text"), 1024)
    assert list(tmp_path.rglob("*.bin")) == []


@pytest.mark.parametrize("content", [b"", b"   \n", b"\x00binary", b"\xff\xfe"])
def test_invalid_content_is_removed(tmp_path: Path, content: bytes) -> None:
    with pytest.raises(InvalidDocumentError):
        save_upload(tmp_path, uuid4(), "test.txt", BytesIO(content), 1024)
    assert list(tmp_path.rglob("*.bin")) == []


def test_size_limit_is_enforced_while_copying(tmp_path: Path) -> None:
    with pytest.raises(InvalidDocumentError):
        save_upload(tmp_path, uuid4(), "test.txt", BytesIO(b"1234567"), 6)
    assert list(tmp_path.rglob("*.bin")) == []
