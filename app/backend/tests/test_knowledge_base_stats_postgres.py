"""知识库统计覆盖跨页任务、版本更新及普通成员的可见范围。"""

from uuid import UUID

from qdrant_client import QdrantClient
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.db.models import DocumentUpload
from zhiju.knowledge_base.indexing import process_index

index_context = _index_context
upload_context = _upload_context


def test_knowledge_base_stats_are_not_paginated_and_respect_upload_owner(
    index_context: tuple[UploadContext, QdrantClient],
) -> None:
    c, _ = index_context
    path = f"/knowledge-bases/{c.kb}/stats"
    first = enqueue(c, b"published")
    process_index(c.engine, c.settings, UUID(str(first["id"])))
    enqueue(c, b"replacement", str(first["document_id"]))
    candidate = enqueue(c, b"new document")
    waiting = c.upload(b"queued")
    with Session(c.engine) as session, session.begin():
        item = session.get(DocumentUpload, waiting)
        assert item is not None
        item.status = "parsed"
        item.index_request = {"document_id": None, "product_version": None}
        # 50 条解析失败，另 1 条已解析但自动建索引失败。
        for n in range(51):
            session.add(
                DocumentUpload(
                    knowledge_base_id=c.kb,
                    uploaded_by=item.uploaded_by,
                    original_name=f"{n}.txt",
                    byte_size=1,
                    content_hash=f"{n:064x}",
                    status="failed" if n < 50 else "parsed",
                    error_code="parse_failed" if n < 50 else "index_request_failed",
                )
            )

    documents = f"/knowledge-bases/{c.kb}/documents"
    for headers in (c.admin, c.member):
        assert {
            doc["id"] for doc in c.client.get(documents, headers=headers).json()
        } == {
            first["document_id"],
            candidate["document_id"],
        }
        assert c.client.get(path, headers=headers).json() == {
            "document_count": 2,
            "searchable_count": 1,
            "processing_count": 3,
            "failed_count": 51,
        }
    visible = c.client.get(documents, headers=c.other).json()
    assert [doc["id"] for doc in visible] == [first["document_id"]]
    assert c.client.get(path, headers=c.other).json() == {
        "document_count": 1,
        "searchable_count": 1,
        "processing_count": 0,
        "failed_count": 0,
    }
    assert c.client.get(path).status_code == 401
    c.client.patch(
        f"/knowledge-bases/{c.kb}", headers=c.admin, json={"status": "archived"}
    ).raise_for_status()
    assert c.client.get(path, headers=c.member).status_code == 404
    assert c.client.get(path, headers=c.admin).json()["searchable_count"] == 0
