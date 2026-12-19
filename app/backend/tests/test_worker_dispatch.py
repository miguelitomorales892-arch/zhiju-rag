"""Qdrant 清理故障不能阻止解析任务投递。"""

import importlib
from unittest.mock import patch
from uuid import uuid4

import pytest

from zhiju.file_rag.vector_store import VectorStoreError


def test_cleanup_outage_does_not_block_upload_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("REDIS_PASSWORD", "test-only")
    worker = importlib.import_module("zhiju.tasks.worker")
    uid = uuid4()
    with (
        patch.object(worker, "create_database_engine") as create_engine,
        patch.object(worker, "get_effective_settings") as effective_settings,
        patch.object(worker, "queue_approved_uploads") as queue_approved,
        patch.object(worker, "cleanup_indexes", side_effect=VectorStoreError("outage")),
        patch.object(worker, "pending_indexes", return_value=[]),
        patch.object(worker, "pending_dispatches", return_value=[uid]),
        patch.object(worker.celery_app, "send_task") as send,
    ):
        worker.dispatch_documents()
    queue_approved.assert_called_once_with(
        create_engine.return_value, effective_settings.return_value
    )
    send.assert_called_once_with("zhiju.process_document", args=[str(uid)])
    task = worker.celery_app.conf.beat_schedule["cleanup-indexes"]
    assert task["schedule"] == 10
