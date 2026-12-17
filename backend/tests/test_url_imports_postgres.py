from datetime import UTC, datetime
from uuid import UUID

import pytest
from qdrant_client import QdrantClient
from test_documents_postgres import UploadContext
from test_indexing_postgres import index_context as index_context
from test_indexing_postgres import upload_context as upload_context

from zhiju.core.errors import InvalidDocumentError
from zhiju.file_rag.url_fetch import FetchedPage
from zhiju.knowledge_base import indexing, url_imports


def page(version: int = 1) -> FetchedPage:
    html = f"<html><h1>Guide</h1><p>Timeout {version * 37} seconds.</p></html>"
    return FetchedPage(
        source_url="https://docs.example.com/guide",
        final_url="https://docs.example.com/guide",
        fetched_at=datetime.now(UTC),
        html=html,
        title="Guide",
        text=f"# Guide\n\nTimeout {version * 37} seconds.",
        version=str(version),
    )


def test_preview_refresh_and_source_versions(
    index_context: tuple[UploadContext, QdrantClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, _ = index_context
    c.settings.url_allowed_hosts = ["docs.example.com"]
    c.settings.upload_max_bytes = 100000
    monkeypatch.setattr(url_imports, "fetch_isolated", lambda *args: page())
    endpoint = f"/knowledge-bases/{c.kb}/url-preview"
    assert (
        c.client.post(
            endpoint, headers=c.member, json={"url": page().source_url}
        ).status_code
        == 403
    )
    first = c.client.post(endpoint, headers=c.admin, json={"url": page().source_url})
    assert first.status_code == 200, first.text
    uid = first.json()["upload"]["id"]
    assert c.state(UUID(uid)) == "url_preview"
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.admin).status_code == 200
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.member).status_code == 404
    assert (
        c.client.post(f"/uploads/{uid}/index", headers=c.admin, json={}).status_code
        == 409
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/url-confirm", headers=c.admin, json={"decision": "approve"}
        ).status_code
        == 200
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/url-confirm", headers=c.admin, json={"decision": "approve"}
        ).status_code
        == 200
    )
    gen1 = c.client.post(f"/uploads/{uid}/index", headers=c.admin, json={}).json()
    indexing.process_index(c.engine, c.settings, UUID(gen1["id"]))
    source1 = f"/documents/{gen1['document_id']}/source?generation_id={gen1['id']}"
    original = c.client.get(source1, headers=c.member)
    assert (
        original.status_code == 200
        and original.headers["x-source-url"] == page().source_url
    )
    same = c.client.post(f"/uploads/{uid}/url-refresh", headers=c.admin)
    assert (
        same.status_code == 200
        and same.json()["unchanged"]
        and same.json()["upload"]["id"] == uid
    )

    def fail(*args: object) -> FetchedPage:
        raise InvalidDocumentError("网页抓取超时")

    monkeypatch.setattr(url_imports, "fetch_isolated", fail)
    assert (
        c.client.post(f"/uploads/{uid}/url-refresh", headers=c.admin).status_code == 422
    )
    assert c.client.get(source1, headers=c.member).text == original.text
    monkeypatch.setattr(url_imports, "fetch_isolated", lambda *args: page(2))
    changed = c.client.post(f"/uploads/{uid}/url-refresh", headers=c.admin).json()
    uid2 = changed["upload"]["id"]
    assert uid2 != uid
    assert (
        c.client.get(source1, headers=c.member).headers["x-source-state"] == "current"
    )
    c.client.post(
        f"/uploads/{uid2}/url-confirm", headers=c.admin, json={"decision": "approve"}
    )
    gen2 = c.client.post(f"/uploads/{uid2}/index", headers=c.admin, json={}).json()
    assert gen2["document_id"] == gen1["document_id"]
    indexing.process_index(c.engine, c.settings, UUID(gen2["id"]))
    old = c.client.get(source1, headers=c.member)
    assert old.text == original.text and old.headers["x-source-state"] == "historical"
    new = c.client.get(
        f"/documents/{gen2['document_id']}/source?generation_id={gen2['id']}",
        headers=c.member,
    )
    assert (
        "74 seconds" in new.text
        and new.headers["x-source-hash"] != old.headers["x-source-hash"]
    )

    # 网页恢复到历史A时仍需显式确认新快照，不能声称当前B未变化。
    monkeypatch.setattr(url_imports, "fetch_isolated", lambda *args: page())
    restored = c.client.post(f"/uploads/{uid2}/url-refresh", headers=c.admin).json()
    uid3 = restored["upload"]["id"]
    assert not restored["unchanged"] and uid3 not in (uid, uid2)
    assert restored["upload"]["status"] == "url_preview"
    c.client.post(
        f"/uploads/{uid3}/url-confirm", headers=c.admin, json={"decision": "approve"}
    )
    gen3 = c.client.post(f"/uploads/{uid3}/index", headers=c.admin, json={}).json()
    assert gen3["document_id"] == gen1["document_id"]
    indexing.process_index(c.engine, c.settings, UUID(gen3["id"]))
    current = c.client.get(
        f"/documents/{gen3['document_id']}/source?generation_id={gen3['id']}",
        headers=c.member,
    )
    assert (
        current.text == original.text and current.headers["x-source-state"] == "current"
    )


def test_revocation_during_fetch_does_not_save_preview(
    upload_context: UploadContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from zhiju.db.models import DocumentUpload, User

    c = upload_context
    c.settings.url_allowed_hosts = ["docs.example.com"]
    c.settings.upload_max_bytes = 100000

    def revoke(*args: object) -> FetchedPage:
        with Session(c.engine) as session, session.begin():
            admin = session.scalar(select(User).where(User.username == "admin"))
            assert admin is not None
            admin.is_admin = False
        return page()

    monkeypatch.setattr(url_imports, "fetch_isolated", revoke)
    result = c.client.post(
        f"/knowledge-bases/{c.kb}/url-preview",
        headers=c.admin,
        json={"url": page().source_url},
    )
    assert result.status_code == 403
    with Session(c.engine) as session:
        assert session.scalar(select(func.count()).select_from(DocumentUpload)) == 0


def test_cancelled_preview_cannot_be_confirmed(
    upload_context: UploadContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = upload_context
    c.settings.url_allowed_hosts = ["docs.example.com"]
    c.settings.upload_max_bytes = 100000
    monkeypatch.setattr(url_imports, "fetch_isolated", lambda *args: page())
    response = c.client.post(
        f"/knowledge-bases/{c.kb}/url-preview",
        headers=c.admin,
        json={"url": page().source_url},
    )
    uid = response.json()["upload"]["id"]
    assert (
        c.client.post(
            f"/uploads/{uid}/url-confirm",
            headers=c.member,
            json={"decision": "approve"},
        ).status_code
        == 403
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/url-confirm", headers=c.admin, json={"decision": "reject"}
        ).status_code
        == 200
    )
    assert (
        c.client.post(
            f"/uploads/{uid}/url-confirm", headers=c.admin, json={"decision": "approve"}
        ).status_code
        == 409
    )
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.admin).status_code == 409
