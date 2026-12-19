"""三种格式经真实存储到检索、问答引用；模型替身仅用于确定性协议检查。"""

from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self
from uuid import UUID, uuid4

import pytest
from langchain_core.messages import BaseMessage
from qdrant_client import QdrantClient
from test_documents_postgres import UploadContext
from test_format_parsing import docx_bytes, pdf_bytes
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context
from test_pdf_tables import ruled_pdf

from zhiju.chat import service
from zhiju.knowledge_base import indexing
from zhiju.model_gateway.chat import ChatModelDelta
from zhiju.settings import Settings

upload_context = _upload_context
index_context = _index_context


@pytest.mark.parametrize(
    ("extension", "with_tables"),
    [("pdf", False), ("pdf", True), ("docx", False), ("html", False)],
)
def test_formats_reach_chat_and_source(
    index_context: tuple[UploadContext, QdrantClient],
    monkeypatch: pytest.MonkeyPatch,
    extension: str,
    with_tables: bool,
) -> None:
    c, _ = index_context
    c.settings.upload_max_bytes = 100000
    data = {
        "pdf": ruled_pdf() if with_tables else pdf_bytes("Timeout is 37 seconds"),
        "docx": docx_bytes(),
        "html": b'<h1 id="timeout">Timeout</h1><p>Timeout is 37 seconds</p>',
    }[extension]
    response = c.client.post(
        f"/knowledge-bases/{c.kb}/uploads",
        headers=c.member,
        files={"files": ("guide." + extension, data, "application/octet-stream")},
    )
    assert response.status_code == 200, response.text
    record = response.json()[0]
    assert record["error"] is None, record
    uid = record["upload"]["id"]
    for route in ["preview", "original"]:
        assert (
            c.client.get(f"/uploads/{uid}/{route}", headers=c.other).status_code == 404
        )
    original = c.client.get(f"/uploads/{uid}/original", headers=c.member)
    assert (
        original.content == data
        and original.headers["content-disposition"] == "attachment"
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/review", headers=c.admin, json={"decision": "approve"}
        ).status_code
        == 200
    )
    c.process(UUID(uid))
    assert c.state(UUID(uid)) == "parsed"
    preview = c.client.get(f"/uploads/{uid}/preview", headers=c.admin)
    assert preview.status_code == 200 and "37" in preview.text
    generation = c.client.post(f"/uploads/{uid}/index", headers=c.admin, json={}).json()
    indexing.process_index(c.engine, c.settings, UUID(generation["id"]))
    hits = c.client.post(
        "/retrieval/search",
        headers=c.other,
        json={
            "query": "timeout",
            "knowledge_base_ids": [str(c.kb)],
            "options": {"document_types": [extension]},
        },
    ).json()["results"]
    assert hits and all(hit["document_type"] == extension for hit in hits)
    for hit in hits:
        assert preview.text[hit["start_offset"] : hit["end_offset"]] == hit["text"]
        assert hit["title_path"]
    source = c.client.get(
        f"/documents/{generation['document_id']}/source?generation_id={generation['id']}",
        headers=c.other,
    )
    assert source.status_code == 200 and source.text == preview.text
    tables_url = f"/documents/{generation['document_id']}/source/tables"
    params = {"generation_id": generation["id"]}
    grids = c.client.get(tables_url, headers=c.other, params=params)
    assert grids.status_code == 200 and grids.headers["X-Source-State"] == "current"
    if with_tables:
        first, second = grids.json()
        assert second["header_page"] == first["page"] == 1 and second["page"] == 2
        start = source.text.index("37")
        selected = c.client.get(
            tables_url,
            headers=c.other,
            params={**params, "start_offset": start, "end_offset": start + 2},
        ).json()
        assert selected == [first]
        assert any(
            cell["start_offset"] == start and cell["end_offset"] == start + 2
            for cell in first["cells"]
        )
        assert "timeout" not in grids.text
        missing = c.client.get(
            tables_url, headers=c.other, params={"generation_id": str(uuid4())}
        )
        assert missing.status_code == 404
    else:
        assert grids.json() == []

    class Model:
        def __init__(self, settings: Settings) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            kind: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            pass

        async def stream(
            self, messages: list[BaseMessage]
        ) -> AsyncIterator[ChatModelDelta]:
            assert "37" in str(messages)
            yield ChatModelDelta('{"status":"answered"}\n超时为37秒。[E1]')

    monkeypatch.setattr(service, "ChatModelClient", Model)
    answer = c.client.post(
        "/chat/stream",
        headers=c.other,
        # 替身向量全部同分；通过该样本真实存在的词项定位正文，避免依赖随机 UUID 排序。
        json={
            "question": "timeout 超时是多少？",
            "knowledge_base_ids": [str(c.kb)],
            "options": {"mode": "keyword"},
        },
    )
    assert "event: done" in answer.text and "37" in answer.text
