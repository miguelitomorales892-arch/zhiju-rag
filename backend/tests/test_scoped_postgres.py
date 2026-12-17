"""独立 PostgreSQL 上验证完整版本清单、预算与证据释放期间的撤权。"""

from collections.abc import Iterator
from contextlib import aclosing
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_documents_postgres import context as _upload_context

from zhiju.auth.service import logout, resolve_session
from zhiju.chat import scoped
from zhiju.core.errors import NotFoundError, UnauthenticatedError
from zhiju.db.models import (
    Document,
    DocumentChunk,
    DocumentUpload,
    IndexGeneration,
    KnowledgeBase,
    User,
)

upload_context = _upload_context


@pytest.fixture
def versions(
    upload_context: UploadContext,
) -> Iterator[tuple[UploadContext, list[UUID]]]:
    c = upload_context
    ids = [uuid4(), uuid4()]
    with Session(c.engine) as session, session.begin():
        user = session.scalars(select(User).where(User.username == "admin")).one()
        doc = Document(
            knowledge_base_id=c.kb, name="版本手册", current_generation_id=ids[1]
        )
        session.add(doc)
        session.flush()
        for n, gid in enumerate(ids):
            body = f"格式：JSON\n端口：800{n}"
            upload = DocumentUpload(
                knowledge_base_id=c.kb,
                uploaded_by=user.id,
                original_name=f"guide-v{n}.txt",
                byte_size=len(body.encode()),
                content_hash=f"{n:064x}",
                status="parsed",
                parsed_text=body,
            )
            session.add(upload)
            session.flush()
            generation = IndexGeneration(
                id=gid,
                document_id=doc.id,
                upload_id=upload.id,
                requested_by=user.id,
                status="published" if n else "retired",
                product_version=f"v{n}",
                chunk_count=1,
                space_signature="a" * 64,
                dimensions=2,
                splitting_version="v2",
                chunk_size=100,
                chunk_overlap=0,
            )
            session.add(generation)
            session.flush()
            session.add(
                DocumentChunk(
                    id=uuid4(),
                    generation_id=gid,
                    ordinal=0,
                    text=body,
                    start_offset=0,
                    end_offset=len(body),
                    start_line=1,
                    end_line=2,
                    title_path="[]",
                )
            )
    try:
        yield c, ids
    finally:
        with c.engine.begin() as connection:
            for table in (DocumentChunk, IndexGeneration, Document):
                connection.execute(delete(table))


@pytest.mark.asyncio
async def test_catalog_scope_release_and_budgets(
    versions: tuple[UploadContext, list[UUID]], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, ids = versions
    token = SecretStr(c.other["Authorization"].split()[1])
    actor = resolve_session(c.engine, token.get_secret_value()).id
    path = f"/knowledge-bases/{c.kb}/comparison-sources"
    catalog = c.client.get(path, headers=c.other)
    assert catalog.status_code == 200
    assert {s["state"] for s in catalog.json()} == {"current", "historical"}
    assert len(c.client.get(path + "?offset=1&limit=1", headers=c.other).json()) == 1
    stream = scoped.stream_scoped(
        c.engine, actor, token, "compare", [c.kb], ids, "端口"
    )
    async with aclosing(stream) as events:
        received = [event async for event in events]
    done = received[-1]
    assert done.event == "done" and done.data["citation_ids"] == ["E1", "E2"]
    assert "8000 [E1]" in str(done.data["answer"]) and "8001 [E2]" in str(
        done.data["answer"]
    )
    for name, value in [("MAX_CHUNKS", 1), ("MAX_CHARS", 4)]:
        with monkeypatch.context() as patch:
            patch.setattr(scoped, name, value)
            stream = scoped.stream_scoped(
                c.engine, actor, token, "compare", [c.kb], ids, "比较"
            )
            async with aclosing(stream) as events:
                received = [event async for event in events]
            assert received[-1].data["status"] == "needs_clarification"
            assert received[-1].data["citation_ids"] == []
    with pytest.raises(NotFoundError):
        async for _ in scoped.stream_scoped(
            c.engine, actor, token, "summary", [uuid4()], [ids[0]], "摘要"
        ):
            pass


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke", ["generation", "session"])
async def test_revoked_historical_evidence_prevents_final_answer(
    versions: tuple[UploadContext, list[UUID]], revoke: str
) -> None:
    c, ids = versions
    token = SecretStr(c.other["Authorization"].split()[1])
    actor = resolve_session(c.engine, token.get_secret_value()).id
    stream = scoped.stream_scoped(
        c.engine, actor, token, "summary", [c.kb], [ids[0]], "摘要"
    )
    async with aclosing(stream) as events:
        async for event in events:
            if event.event == "evidence":
                break
        if revoke == "session":
            logout(c.engine, token.get_secret_value())
        else:
            with c.engine.begin() as connection:
                connection.execute(
                    update(IndexGeneration)
                    .where(IndexGeneration.id == ids[0])
                    .values(status="deleting")
                )
        with pytest.raises(
            UnauthenticatedError if revoke == "session" else NotFoundError
        ):
            await anext(events)


@pytest.mark.asyncio
async def test_compare_across_libraries_requires_both_to_remain_open(
    versions: tuple[UploadContext, list[UUID]],
) -> None:
    c, ids = versions
    token = SecretStr(c.other["Authorization"].split()[1])
    actor = resolve_session(c.engine, token.get_secret_value()).id
    second = c.client.post(
        "/knowledge-bases", headers=c.admin, json={"name": "第二资料库"}
    )
    assert second.status_code == 201
    library_id = UUID(second.json()["id"])
    with Session(c.engine) as session, session.begin():
        old = session.get(IndexGeneration, ids[0])
        assert old is not None
        second_doc = Document(
            knowledge_base_id=library_id, name="独立资料", current_generation_id=old.id
        )
        session.add(second_doc)
        session.flush()
        old.document_id, old.status = second_doc.id, "published"
        session.execute(
            update(DocumentUpload)
            .where(DocumentUpload.id == old.upload_id)
            .values(knowledge_base_id=library_id)
        )
    with pytest.raises(NotFoundError):
        async for _ in scoped.stream_scoped(
            c.engine, actor, token, "compare", [c.kb], ids, "格式"
        ):
            pass
    stream = scoped.stream_scoped(
        c.engine, actor, token, "compare", [library_id, c.kb], ids, "格式"
    )
    async with aclosing(stream) as events:
        async for event in events:
            if event.event == "evidence":
                rows = event.data["citations"]
                assert isinstance(rows, list)
                assert [row["knowledge_base_id"] for row in rows] == [library_id, c.kb]
                break
        with c.engine.begin() as connection:
            connection.execute(
                update(KnowledgeBase)
                .where(KnowledgeBase.id == library_id)
                .values(status="archived")
            )
        with pytest.raises(NotFoundError):
            await anext(events)
    assert (
        c.client.get(
            f"/knowledge-bases/{library_id}/comparison-sources", headers=c.other
        ).status_code
        == 404
    )
