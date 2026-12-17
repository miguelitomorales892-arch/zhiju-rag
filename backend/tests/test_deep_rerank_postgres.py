"""在真实索引上模拟预留等待，验证配额降级与外发前的可见性复核。"""

import json
from uuid import UUID

import pytest
from pydantic import SecretStr
from qdrant_client import QdrantClient
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.chat import budget
from zhiju.knowledge_base import indexing
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded
from zhiju.model_gateway.rerank import RerankClient

upload_context = _upload_context
index_context = _index_context


@pytest.mark.parametrize("revoke", [False, True])
def test_deep_rerank_refusal_or_revocation_before_external_send(
    index_context: tuple[UploadContext, QdrantClient],
    monkeypatch: pytest.MonkeyPatch,
    revoke: bool,
) -> None:
    c, _ = index_context
    c.settings.rerank_base_url = "https://rerank.example.test"
    c.settings.rerank_model = "offline-test"
    c.settings.rerank_api_key = SecretStr("test")
    generation = enqueue(c, b"# timeout\nTimeout is exactly 37 seconds.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    reserves: list[str] = []

    def reserve(self: budget.DeepBudget, component: str, amount: int) -> None:
        reserves.append(component)
        if revoke:
            # 新的事务模拟另一名维护者在预留锁等待期间撤回当前文件。
            assert (
                c.client.delete(
                    f"/documents/{generation['document_id']}", headers=c.admin
                ).status_code
                == 202
            )
        else:
            raise DeepBudgetExceeded("request_budget")

    def reject_rerank(*args: object) -> None:
        pytest.fail("quota refusal/revoked content must never reach the provider")

    monkeypatch.setattr(budget.DeepBudget, "reserve", reserve)
    monkeypatch.setattr(RerankClient, "rerank", reject_rerank)
    body = {
        "deep_search": True,
        "question": "timeout? 后续步骤？",
        "knowledge_base_ids": [str(c.kb)],
        "options": {"mode": "keyword", "rerank": True},
    }
    response = c.client.post("/chat/stream", headers=c.member, json=body)
    assert response.status_code == 200 and reserves == ["rerank"]
    events = [
        json.loads(line[6:])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    if revoke:
        assert (
            events[-1]["code"] == "source_unavailable" and events[-1]["clear_evidence"]
        )
        assert "exactly 37" not in response.text
    else:
        assert events[-1]["status"] == "search_incomplete" and events[-1][
            "citation_ids"
        ] == ["E1"]
        assert any(
            event.get("stop_reason") == "request_budget"
            and "后续步骤" in event["unresolved"]
            for event in events
        )
        assert any(
            event.get("citations") and "exactly 37" in event["citations"][0]["text"]
            for event in events
        )
