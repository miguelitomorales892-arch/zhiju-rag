from uuid import UUID

import pytest
from test_documents_postgres import UploadContext
from test_documents_postgres import context as context

from zhiju.file_rag.ocr import OcrPage, ParsedDocument
from zhiju.knowledge_base import documents, indexing


def test_quality_review_blocks_index_and_is_admin_only(
    context: UploadContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = context
    uid = c.upload(approve=True)
    monkeypatch.setattr(
        documents,
        "parse_document",
        lambda *args: ParsedDocument(
            text="# PDF · 第 1 页\n\n超时 37 秒",
            pages=[
                OcrPage(page=1, text="超时 37 秒", min_score=0.4, warnings=["低置信度"])
            ],
        ),
    )
    # 使用 PDF 名称经过结构化解析接口；原件校验在解析器单测覆盖。
    from sqlalchemy.orm import Session

    from zhiju.db.models import DocumentUpload

    with Session(c.engine) as session, session.begin():
        item = session.get(DocumentUpload, uid)
        assert item is not None
        item.original_name = "scan.pdf"
    c.process(uid)
    assert c.state(uid) == "needs_review"
    indexing.queue_approved_uploads(c.engine, c.settings)
    assert not indexing.pending_indexes(c.engine)
    state = c.client.get(f"/uploads/{uid}", headers=c.admin).json()
    assert state["parse_report"]["pages"][0]["page"] == 1
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.member).status_code == 200
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.other).status_code == 404
    assert (
        c.client.post(f"/uploads/{uid}/index", headers=c.admin, json={}).status_code
        == 409
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/quality-review",
            headers=c.member,
            json={"decision": "approve"},
        ).status_code
        == 403
    )
    response = c.client.post(
        f"/uploads/{uid}/quality-review", headers=c.admin, json={"decision": "approve"}
    )
    assert response.status_code == 200, response.text
    assert response.json()["auto_index_pending"]
    assert (
        response.json()["status"] == "parsed" and response.json()["quality_reviewed_by"]
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/quality-review",
            headers=c.admin,
            json={"decision": "approve"},
        ).status_code
        == 200
    )


def test_cancelled_review_cannot_be_approved(context: UploadContext) -> None:
    from sqlalchemy.orm import Session

    from zhiju.db.models import DocumentUpload

    c = context
    uid = c.upload(approve=True)
    with Session(c.engine) as session, session.begin():
        item = session.get(DocumentUpload, uid)
        assert item is not None
        item.status = "needs_review"
        item.parsed_text = "待复核"
    assert c.client.post(f"/uploads/{uid}/cancel", headers=c.member).status_code == 200
    assert (
        c.client.post(
            f"/uploads/{uid}/quality-review",
            headers=c.admin,
            json={"decision": "approve"},
        ).status_code
        == 409
    )
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.member).status_code == 409


def test_reparse_creates_new_revision_without_overwriting(
    context: UploadContext,
) -> None:
    c = context
    from test_format_parsing import pdf_bytes

    c.settings.upload_max_bytes = 100000
    record = c.client.post(
        f"/knowledge-bases/{c.kb}/uploads",
        headers=c.member,
        files={
            "files": (
                "scan.pdf",
                pdf_bytes("Native timeout 37 seconds"),
                "application/pdf",
            )
        },
    ).json()[0]
    uid = UUID(record["upload"]["id"])
    c.client.post(
        f"/uploads/{uid}/review", headers=c.admin, json={"decision": "approve"}
    )
    c.process(uid)
    assert (
        c.client.post(
            f"/uploads/{uid}/reparse", headers=c.member, json={"mode": "force"}
        ).status_code
        == 403
    )
    response = c.client.post(
        f"/uploads/{uid}/reparse", headers=c.admin, json={"mode": "force"}
    )
    assert response.status_code == 200, response.text
    child = response.json()
    assert child["id"] != str(uid) and child["processing_version"] == 2
    assert child["parse_mode"] == "force" and child["status"] == "queued"
    assert c.state(uid) == "parsed"
    assert (
        "Native timeout 37 seconds"
        in c.client.get(f"/uploads/{uid}/preview", headers=c.admin).text
    )
