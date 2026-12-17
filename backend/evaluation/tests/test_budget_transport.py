"""官方评分HTTP链路实际经过共享账本，超额不外发，失败全批停止。"""

from pathlib import Path

import httpx
import pytest
from evaluation.batch_budget import BatchBudget
from evaluation.budget_transport import BudgetTransport
from evaluation.ragas_product import EmbeddingConfig, score_product_metric
from evaluation.tests.test_ragas_evaluation import config, reply, sample
from evaluation.tests.test_ragas_product import annotation


@pytest.mark.asyncio
async def test_http_failure_stops_other_component(tmp_path: Path) -> None:
    ledger = BatchBudget.create(
        tmp_path / "b.db", {"chat": 2, "embedding": 2}, manifest_sha256="a" * 64
    )
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(429)

    async with httpx.AsyncClient(
        transport=BudgetTransport(httpx.MockTransport(handler), ledger, "chat", "m1")
    ) as client:
        assert (await client.post("https://example.invalid/chat")).status_code == 429
    async with httpx.AsyncClient(
        transport=BudgetTransport(
            httpx.MockTransport(handler), ledger, "embedding", "m2"
        )
    ) as client:
        with pytest.raises(ValueError):
            await client.post("https://example.invalid/embedding")
    assert len(calls) == 1 and ledger.snapshot()["used"] == {"chat": 1, "embedding": 0}


@pytest.mark.asyncio
async def test_network_error_is_counted_once(tmp_path: Path) -> None:
    ledger = BatchBudget.create(
        tmp_path / "b.db", {"chat": 2}, manifest_sha256="a" * 64
    )

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(
        transport=BudgetTransport(httpx.MockTransport(handler), ledger, "chat", "m1")
    ) as client:
        with pytest.raises(httpx.ConnectError):
            await client.post("https://example.invalid/chat")
    assert ledger.snapshot()["used"]["chat"] == 1
    assert ledger.snapshot()["stopped"] == "network_failure"


@pytest.mark.asyncio
async def test_real_ragas_adapter_cannot_send_third_call_over_shared_cap(
    tmp_path: Path,
) -> None:
    ledger = BatchBudget.create(
        tmp_path / "b.db", {"chat": 2}, manifest_sha256="a" * 64
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return reply({"question": "What happened?", "noncommittal": 0})

    case = sample()
    result = await score_product_metric(
        case,
        annotation(case),
        config(),
        tmp_path / "metric",
        metric="answer_relevancy",
        embedding=EmbeddingConfig("test", "https://example.invalid/v1", "secret"),
        transport=BudgetTransport(
            httpx.MockTransport(handler), ledger, "chat", "metric1"
        ),
    )
    assert calls == 2 and result["status"] == "unknown" and result["fatal"]
    assert ledger.snapshot()["used"]["chat"] == 2
