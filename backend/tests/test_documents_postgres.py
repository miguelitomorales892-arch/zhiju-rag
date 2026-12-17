"""真实 PostgreSQL 验收：上传隔离、审核、任务恢复及删除中断。"""

import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pwdlib import PasswordHash
from sqlalchemy import Engine, delete, inspect, select
from sqlalchemy.orm import Session

from zhiju.core.errors import NotFoundError
from zhiju.db.models import AuthSession, DocumentUpload, KnowledgeBase, LoginLimit, User
from zhiju.db.session import create_database_engine
from zhiju.file_rag.storage import source_path
from zhiju.knowledge_base import documents
from zhiju.main import create_app
from zhiju.settings import Settings


@dataclass
class UploadContext:
    """仅保存独立测试环境的连接和测试身份。"""

    client: TestClient
    engine: Engine
    settings: Settings
    admin: dict[str, str] = field(repr=False)
    member: dict[str, str] = field(repr=False)
    other: dict[str, str] = field(repr=False)
    kb: UUID

    def upload(self, text: bytes = b"hello", approve: bool = False) -> UUID:
        response = self.client.post(
            f"/knowledge-bases/{self.kb}/uploads",
            headers=self.member,
            files={"files": ("guide.md", text, "text/markdown")},
        )
        assert response.status_code == 200
        record = response.json()[0]
        assert record["error"] is None
        upload_id = UUID(record["upload"]["id"])
        if approve:
            assert (
                self.client.post(
                    f"/uploads/{upload_id}/review",
                    headers=self.admin,
                    json={"decision": "approve"},
                ).status_code
                == 200
            )
        return upload_id

    def state(self, upload_id: UUID) -> str:
        value = self.client.get(f"/uploads/{upload_id}", headers=self.admin).json()[
            "status"
        ]
        assert isinstance(value, str)
        return value

    def process(self, upload_id: UUID) -> None:
        documents.process_upload(
            self.engine,
            self.settings.data_root,
            upload_id,
            self.settings.upload_max_bytes,
        )


@pytest.fixture
def context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[UploadContext]:
    """拒绝开发数据库；每个场景使用独立文件目录并重置专用测试表。"""
    config = os.environ.get("ZHIJU_MIGRATION_TEST_ENV")
    if not config:
        pytest.skip("需要显式配置的已迁移临时 PostgreSQL")
    for setting_name in Settings.model_fields:
        monkeypatch.delenv(setting_name.upper(), raising=False)
    settings = Settings(
        _env_file=Path(config),
        data_root=tmp_path,
        upload_max_bytes=128,
        upload_batch_limit=2,
    )
    assert settings.app_env == "test"
    assert settings.postgres_db.startswith("zhiju_migration_test_")
    assert settings.postgres_user == "migration_test"
    engine = create_database_engine(settings)
    with engine.begin() as connection:
        for model in (DocumentUpload, AuthSession, LoginLimit, KnowledgeBase, User):
            connection.execute(delete(model))
    password = "test-only-password"
    with Session(engine) as session, session.begin():
        for name in ("admin", "member", "other"):
            session.add(
                User(
                    username=name,
                    is_admin=name == "admin",
                    password_hash=PasswordHash.recommended().hash(password),
                )
            )
    try:
        with (
            patch("zhiju.main.create_database_engine", return_value=engine),
            TestClient(create_app(settings)) as client,
        ):
            headers = []
            for name in ("admin", "member", "other"):
                response = client.post(
                    "/auth/login", json={"username": name, "password": password}
                )
                assert response.status_code == 200
                headers.append(
                    {"Authorization": "Bearer " + response.json()["access_token"]}
                )
            response = client.post(
                "/knowledge-bases", headers=headers[0], json={"name": "测试资料"}
            )
            assert response.status_code == 201
            yield UploadContext(
                client,
                engine,
                settings,
                headers[0],
                headers[1],
                headers[2],
                UUID(response.json()["id"]),
            )
    finally:
        engine.dispose()


def test_upload_approval_privacy_and_preview(context: UploadContext) -> None:
    """重复上传不重复建任务，待审及解析预览都不能跨账号读取。"""
    c = context
    content = "# 标题\n<script>不执行</script>".encode()
    uid = c.upload(content)
    assert c.state(uid) == "pending"
    assert c.upload(content) == uid
    assert len(list((c.settings.data_root / "files").glob("*.bin"))) == 1
    assert c.client.get(f"/uploads/{uid}", headers=c.other).status_code == 404
    assert (
        c.client.get(f"/knowledge-bases/{c.kb}/uploads", headers=c.other).json() == []
    )
    duplicate = c.client.post(
        f"/knowledge-bases/{c.kb}/uploads",
        headers=c.other,
        files={"files": ("other.txt", content, "text/plain")},
    ).json()[0]
    assert duplicate["upload"] is None and str(uid) not in duplicate["error"]
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.member).status_code == 409
    assert (
        c.client.post(
            f"/uploads/{uid}/review", headers=c.member, json={"decision": "approve"}
        ).status_code
        == 403
    )
    c.process(uid)
    assert c.state(uid) == "pending"
    for _ in range(2):
        assert (
            c.client.post(
                f"/uploads/{uid}/review", headers=c.admin, json={"decision": "approve"}
            ).json()["status"]
            == "queued"
        )
    c.process(uid)
    c.process(uid)
    assert c.state(uid) == "parsed"
    preview = c.client.get(f"/uploads/{uid}/preview", headers=c.member)
    assert preview.text == content.decode()
    assert preview.headers["content-type"].startswith("text/plain")
    assert preview.headers["x-content-type-options"] == "nosniff"
    assert preview.headers["cache-control"] == "no-store"
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.other).status_code == 404
    assert c.client.get(f"/uploads/{uid}", headers=c.member).json()["attempts"] == 1


def test_upload_batch_limits_and_partial_failure(context: UploadContext) -> None:
    c = context
    url = f"/knowledge-bases/{c.kb}/uploads"
    assert c.client.post(url, files={"files": ("x.txt", b"test")}).status_code == 401
    result = c.client.post(
        url,
        headers=c.member,
        files=[
            ("files", ("ok.txt", b"one", "text/plain")),
            ("files", ("bad.pdf", b"invalid", "application/pdf")),
        ],
    ).json()
    assert result[0]["upload"]["status"] == "pending" and result[1]["error"]
    large = c.client.post(
        url, headers=c.member, files={"files": ("big.txt", b"x" * 129, "text/plain")}
    ).json()[0]
    assert large["upload"] is None and large["error"]
    assert (
        c.client.post(
            url,
            headers=c.member,
            files=[("files", (f"{i}.txt", b"x", "text/plain")) for i in range(3)],
        ).status_code
        == 400
    )
    # 超过整个请求上限，包含没有可信 Content-Length 的流式请求。
    response = c.client.post(
        url,
        headers={**c.member, "Content-Type": "multipart/form-data; boundary=test"},
        content=iter(
            [
                b'--test\r\nContent-Disposition: form-data; name="files"; filename="a.txt"\r\n\r\n',
                b"x" * (1024 * 1024 + 512),
            ]
        ),
    )
    assert response.status_code == 413


def test_failure_retry_and_expired_lease(context: UploadContext) -> None:
    c = context
    uid = c.upload(approve=True)
    original = source_path(c.settings.data_root, uid)
    original.write_bytes(b"tampered")
    c.process(uid)
    assert c.state(uid) == "failed"
    assert (
        c.client.get(f"/uploads/{uid}", headers=c.member).json()["error_code"]
        == "source_unavailable_or_changed"
    )
    original.write_bytes(b"hello")
    assert (
        c.client.post(f"/uploads/{uid}/retry", headers=c.member).json()["status"]
        == "queued"
    )
    with Session(c.engine) as session, session.begin():
        item = session.get(DocumentUpload, uid)
        assert item is not None
        item.status, item.attempts = "processing", 1
        item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    assert uid in documents.pending_dispatches(c.engine)
    c.process(uid)
    assert c.state(uid) == "parsed"
    uid2 = c.upload(b"interrupted", approve=True)
    with Session(c.engine) as session, session.begin():
        item = session.get(DocumentUpload, uid2)
        assert item is not None
        item.status, item.attempts = "processing", 3
        item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    assert uid2 not in documents.pending_dispatches(c.engine)
    assert c.state(uid2) == "failed"


def test_cancel_and_reject_stop_processing(context: UploadContext) -> None:
    c = context
    uid = c.upload(approve=True)
    assert c.client.post(f"/uploads/{uid}/cancel", headers=c.other).status_code == 404
    assert (
        c.client.post(f"/uploads/{uid}/cancel", headers=c.member).json()["status"]
        == "cancelled"
    )
    c.process(uid)
    assert c.state(uid) == "cancelled"
    uid2 = c.upload(b"rejected")
    assert (
        c.client.post(
            f"/uploads/{uid2}/review", headers=c.admin, json={"decision": "reject"}
        ).json()["status"]
        == "rejected"
    )
    c.process(uid2)
    assert c.state(uid2) == "rejected"
    assert c.client.post(f"/uploads/{uid2}/retry", headers=c.member).status_code == 409


@pytest.mark.parametrize("change", ["archive", "disable", "delete"])
def test_access_change_during_processing_discards_result(
    context: UploadContext, change: str
) -> None:
    """模拟读取期间发生撤权/删除，迟到任务不能重新发布内容。"""
    c = context
    uid = c.upload(approve=True)

    def change_access(*args: object) -> str:
        if change == "archive":
            assert (
                c.client.patch(
                    f"/knowledge-bases/{c.kb}",
                    headers=c.admin,
                    json={"status": "archived"},
                ).status_code
                == 200
            )
        elif change == "delete":
            assert (
                c.client.delete(f"/knowledge-bases/{c.kb}", headers=c.admin).status_code
                == 204
            )
        else:
            with Session(c.engine) as session, session.begin():
                member = session.scalar(select(User).where(User.username == "member"))
                assert member is not None
                member.is_active = False
        return "late result must not publish"

    with patch("zhiju.knowledge_base.documents.read_text", side_effect=change_access):
        c.process(uid)
    with Session(c.engine) as session:
        item = session.get(DocumentUpload, uid)
        assert item is not None and item.parsed_text is None
        assert item.status == ("deleted" if change == "delete" else "failed")


def test_revoked_admin_cannot_change_other_upload(context: UploadContext) -> None:
    """请求拿到旧身份后被撤销管理员，业务事务仍须重新检查所有权。"""
    c = context
    uid = c.upload(approve=True)
    with Session(c.engine) as session:
        stale_admin = session.scalar(select(User).where(User.username == "admin"))
        assert stale_admin is not None and stale_admin.is_admin
    with Session(c.engine) as session, session.begin():
        current = session.get(User, stale_admin.id)
        assert current is not None
        current.is_admin = False
    with pytest.raises(NotFoundError):
        documents.change_upload(c.engine, stale_admin, uid, "cancel")
    with Session(c.engine) as session:
        item = session.get(DocumentUpload, uid)
        assert item is not None and item.status == "queued"


def test_status_queries_do_not_load_document_text(context: UploadContext) -> None:
    """分页状态接口不能在内存中物化所有文件正文。"""
    c = context
    uid = c.upload(approve=True)
    c.process(uid)
    with Session(c.engine) as session:
        actor = session.scalar(select(User).where(User.username == "member"))
        assert actor is not None
    items = documents.list_uploads(c.engine, actor, c.kb, 0, 100)
    assert len(items) == 1 and "parsed_text" in inspect(items[0]).unloaded
    assert "parsed_text" in inspect(documents.get_upload(c.engine, actor, uid)).unloaded


def test_delete_failure_is_hidden_and_retryable(context: UploadContext) -> None:
    c = context
    uid = c.upload(approve=True)
    c.process(uid)
    with patch("pathlib.Path.unlink", side_effect=PermissionError("test file locked")):
        assert (
            c.client.delete(f"/knowledge-bases/{c.kb}", headers=c.admin).status_code
            == 409
        )
    assert (
        c.client.get(f"/knowledge-bases/{c.kb}", headers=c.admin).json()["status"]
        == "delete_failed"
    )
    assert c.client.get(f"/knowledge-bases/{c.kb}", headers=c.member).status_code == 404
    assert c.client.get(f"/uploads/{uid}/preview", headers=c.admin).status_code == 404
    assert source_path(c.settings.data_root, uid).exists()
    assert (
        c.client.delete(f"/knowledge-bases/{c.kb}", headers=c.admin).status_code == 204
    )
    assert not source_path(c.settings.data_root, uid).exists()
    assert (
        c.client.delete(f"/knowledge-bases/{c.kb}", headers=c.admin).status_code == 204
    )
