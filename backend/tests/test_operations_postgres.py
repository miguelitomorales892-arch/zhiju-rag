"""配置并发、反馈归属和非敏感运行摘要的真实数据库验证。"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_documents_postgres import UploadContext
from test_documents_postgres import context as context

from zhiju.db.models import ExecutionTrace, User
from zhiju.model_gateway.configuration import get_effective_settings


def test_admin_audit_records_only_committed_changes(context: UploadContext) -> None:
    """失败及幂等请求不重复留痕，审计不包含密码或资料内容。"""
    c = context
    assert c.client.get("/operations/audit", headers=c.member).status_code == 403
    initial = c.client.get("/operations/audit", headers=c.admin).json()[0]
    assert initial["target_id"] == str(c.kb) and initial["action"] == "创建知识库"

    account = {"username": "audited", "password": "private-test-secret"}
    created = c.client.post("/users", headers=c.admin, json=account)
    assert created.status_code == 201
    assert c.client.post("/users", headers=c.admin, json=account).status_code == 409
    uid = created.json()["id"]
    endpoint = f"/users/{uid}"
    for _ in range(2):
        response = c.client.patch(endpoint, headers=c.admin, json={"is_active": False})
        assert response.status_code == 200
    reset = c.client.post(
        endpoint + "/reset-password",
        headers=c.admin,
        json={"new_password": "private-test-reset"},
    )
    assert reset.status_code == 204
    upload = c.upload(b"private-test-content", approve=True)
    repeated = c.client.post(
        f"/uploads/{upload}/review", headers=c.admin, json={"decision": "approve"}
    )
    assert repeated.status_code == 200
    result = c.client.get("/operations/audit", headers=c.admin)
    assert result.status_code == 200 and "private-test-" not in result.text
    changes = [row for row in result.json() if row["id"] > initial["id"]]
    assert [(row["action"], row["target_id"]) for row in changes] == [
        ("批准上传", str(upload)),
        ("重置密码", uid),
        ("停用账号", uid),
        ("创建成员", uid),
    ]
    assert changes[1]["target_name"] == "audited"
    assert all(row["actor_name"] == "admin" for row in changes)


@pytest.mark.parametrize("component", ["llm", "embedding", "rerank"])
def test_model_probe_daily_limit_blocks_external_call(
    context: UploadContext, monkeypatch: pytest.MonkeyPatch, component: str
) -> None:
    from zhiju.api.routes import operations

    c = context
    c.settings.model_daily_token_budget = 0

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("Probe must respect the shared daily budget before external calls")

    monkeypatch.setattr(operations, "ChatModelClient", forbidden)
    monkeypatch.setattr(operations, "_test_sync", forbidden)
    response = c.client.post(
        "/operations/models/test",
        headers=c.admin,
        json={"component": component, "options": {}},
    )
    assert response.status_code == 429
    assert "预算" in response.json()["detail"]


def test_configuration_revision_switch_and_rollback(context: UploadContext) -> None:
    c = context
    assert c.client.get("/operations/models", headers=c.member).status_code == 403
    original = c.client.get("/operations/models", headers=c.admin)
    assert original.status_code == 200
    body = original.json()
    assert body["limits"]["parallel_answers"] == c.settings.chat_max_concurrent
    assert "api_key" not in original.text and "password" not in original.text
    options = {**body["options"], "llm_model": "answer-b"}
    changed = c.client.post(
        "/operations/models",
        headers=c.admin,
        json={"expected_version": body["version"], "options": options},
    )
    assert changed.status_code == 200, changed.text
    assert get_effective_settings(c.engine, c.settings).llm_model == "answer-b"
    assert (
        c.client.post(
            "/operations/models",
            headers=c.admin,
            json={"expected_version": body["version"], "options": options},
        ).status_code
        == 409
    )
    current = changed.json()
    baseline = current["history"][-1]["id"]
    restored = c.client.post(
        f"/operations/models/{baseline}/restore",
        headers=c.admin,
        json={"expected_version": current["version"]},
    )
    assert restored.status_code == 200
    assert restored.json()["options"] == body["options"]
    assert len(restored.json()["history"]) == 3
    audit = c.client.get("/operations/audit", headers=c.admin).json()
    assert audit[0]["action"] == f"恢复模型配置至版本 {baseline}"
    assert audit[1]["action"] == "保存模型配置"
    assert audit[1]["target_id"] == str(current["history"][0]["id"])


def test_trace_feedback_authorization_retention_and_privacy(
    context: UploadContext,
) -> None:
    c = context
    trace_id = uuid4()
    with Session(c.engine) as session, session.begin():
        owner = session.scalar(select(User.id).where(User.username == "member"))
        session.add(
            ExecutionTrace(
                id=trace_id,
                owner_id=owner,
                details={
                    "stage": "retrieving",
                    "status": "failed",
                    "config_version": "version-test",
                    "cost": "unknown",
                    "usage": None,
                },
            )
        )
    endpoint = f"/operations/traces/{trace_id}"
    assert c.client.get(endpoint, headers=c.other).status_code == 404
    assert c.client.get(endpoint, headers=c.member).json()["details"]["usage"] is None
    payload = {"trace_id": str(trace_id), "category": "missing", "comment": "公开反馈"}
    assert (
        c.client.post("/operations/feedback", headers=c.other, json=payload).status_code
        == 404
    )
    sent = c.client.post("/operations/feedback", headers=c.member, json=payload)
    assert sent.status_code == 200, sent.text
    assert (
        c.client.post("/operations/feedback", headers=c.member, json=payload).json()[
            "id"
        ]
        == sent.json()["id"]
    )
    assert c.client.get("/operations/feedback", headers=c.member).status_code == 403
    queue = c.client.get("/operations/feedback", headers=c.admin).json()
    assert queue[0]["details"]["config_version"] == "version-test"
    assert "question" not in queue[0] and "answer" not in queue[0]
    feedback_endpoint = f"/operations/feedback/{sent.json()['id']}"
    assert (
        c.client.patch(
            feedback_endpoint, headers=c.admin, json={"status": "resolved"}
        ).status_code
        == 200
    )
    assert c.client.delete("/operations/history", headers=c.member).status_code == 403
    with Session(c.engine) as session, session.begin():
        row = session.get(ExecutionTrace, trace_id)
        assert row is not None
        row.created_at = datetime.now(UTC) - timedelta(days=31)
    assert c.client.get(endpoint, headers=c.member).status_code == 404
    assert c.client.get("/operations/feedback", headers=c.admin).json() == []
    assert (
        c.client.patch(
            feedback_endpoint, headers=c.admin, json={"status": "reviewed"}
        ).status_code
        == 404
    )
    assert c.client.delete("/operations/history", headers=c.admin).status_code == 200
    with Session(c.engine) as session:
        assert session.get(ExecutionTrace, trace_id) is None


def test_ingestion_summary_has_task_ids_but_no_document_text(
    context: UploadContext,
) -> None:
    c = context
    upload_id = c.upload(b"PRIVATE_MARKER_S14")
    from zhiju.knowledge_base.operations import summary

    with Session(c.engine) as session:
        actor = session.scalar(select(User.id).where(User.username == "admin"))
        assert actor is not None
    summary(c.engine, actor)
    response = c.client.get("/operations/summary", headers=c.admin)
    assert response.status_code == 200
    assert "PRIVATE_MARKER_S14" not in response.text
    assert any(item["id"] == str(upload_id) for item in response.json()["uploads"])
    assert c.client.get("/operations/summary", headers=c.member).status_code == 403


def test_ingestion_execution_summary(context: UploadContext) -> None:
    c = context
    uid = c.upload(b"trace parse", approve=True)
    c.process(uid)
    rows = c.client.get("/operations/summary", headers=c.admin).json()["uploads"]
    details = next(row["execution"] for row in rows if row["id"] == str(uid))
    assert details["stage"] == "parsing" and details["total_ms"] >= 0
    assert details["usage"] is None and details["cost"] == "unknown"
    assert "trace parse" not in str(details)


def test_stream_failure_correlates_request_and_safe_trace(
    context: UploadContext,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from collections.abc import AsyncIterator

    from zhiju.api.routes import chat
    from zhiju.chat.types import ChatEvent
    from zhiju.model_gateway.chat import ChatModelError

    async def source(*args: object) -> AsyncIterator[ChatEvent]:
        yield ChatEvent("start", {"request_id": "internal"})
        yield ChatEvent("status", {"stage": "generating"})
        raise ChatModelError("模型暂不可用")

    monkeypatch.setattr(chat, "stream_task", source)
    c = context
    response = c.client.post(
        "/chat/stream",
        headers=c.member,
        json={"question": "PRIVATE_TEST_MARKER", "knowledge_base_ids": [str(c.kb)]},
    )
    assert response.status_code == 200 and "event: error" in response.text
    trace_id = response.headers["x-request-id"]
    assert trace_id in response.text
    details = c.client.get(f"/operations/traces/{trace_id}", headers=c.member).json()[
        "details"
    ]
    assert details["status"] == "failed" and details["stage"] == "generating"
    assert details["error_type"] == "ChatModelError"
    assert "PRIVATE_TEST_MARKER" not in str(details) + caplog.text


def test_deleted_turn_removes_precreated_trace(context: UploadContext) -> None:
    from uuid import uuid4

    from zhiju.chat.observation import persist_trace
    from zhiju.db.models import AnswerFeedback

    c = context
    with Session(c.engine) as session:
        actor = session.scalar(select(User.id).where(User.username == "member"))
        assert actor is not None
    trace_id = uuid4()
    persist_trace(c.engine, actor, trace_id, None, {"status": "running"})
    response = c.client.post(
        "/operations/feedback",
        headers=c.member,
        json={"trace_id": str(trace_id), "category": "other", "comment": "test"},
    )
    assert response.status_code == 200
    persist_trace(c.engine, actor, trace_id, uuid4(), {"status": "failed"})
    with Session(c.engine) as session:
        assert session.get(ExecutionTrace, trace_id) is None
        assert (
            session.scalar(
                select(AnswerFeedback).where(AnswerFeedback.trace_id == trace_id)
            )
            is None
        )


def test_delete_running_conversation_cascades_trace_and_feedback(
    context: UploadContext,
) -> None:
    from zhiju.chat import private_store
    from zhiju.chat.observation import persist_trace
    from zhiju.db.models import AnswerFeedback

    c = context
    with Session(c.engine) as session:
        actor = session.scalar(select(User.id).where(User.username == "member"))
        assert actor is not None
    conversation = private_store.create_conversation(c.engine, actor, "公开测试")
    turn = private_store.begin_turn(
        c.engine,
        actor,
        conversation.id,
        "公开问题",
        {"knowledge_base_ids": [str(c.kb)], "task": "qa", "options": {}},
    )
    trace_id = uuid4()
    persist_trace(c.engine, actor, trace_id, turn.id, {"status": "running"})
    assert (
        c.client.post(
            "/operations/feedback",
            headers=c.member,
            json={"trace_id": str(trace_id), "category": "other"},
        ).status_code
        == 200
    )
    assert (
        c.client.delete(
            f"/conversations/{conversation.id}", headers=c.member
        ).status_code
        == 204
    )
    persist_trace(c.engine, actor, trace_id, turn.id, {"status": "failed"})
    with Session(c.engine) as session:
        assert session.get(ExecutionTrace, trace_id) is None
        assert (
            session.scalar(
                select(AnswerFeedback).where(AnswerFeedback.trace_id == trace_id)
            )
            is None
        )
