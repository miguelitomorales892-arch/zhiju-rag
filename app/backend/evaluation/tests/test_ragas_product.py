"""真实官方指标配合HTTP边界替身，不向供应商发出请求。"""

import asyncio
import base64
import json
import struct
from pathlib import Path
from typing import Any

import httpx
import pytest
from evaluation.quality_protocol import ResponseAnnotation, case_fingerprint
from evaluation.ragas_evaluation import RagasConfig
from evaluation.ragas_product import EmbeddingConfig, score_product_metric
from evaluation.tests.test_ragas_evaluation import config, reply, sample


def annotation(case: dict[str, Any], kind: str = "answer") -> ResponseAnnotation:
    return ResponseAnnotation.model_validate(
        {
            "input_sha256": case_fingerprint(case),
            "response_kind": kind,
            "source": "ai_assisted",
            "reviewer": "offline-test",
            "reason": "fixture",
        }
    )


@pytest.mark.asyncio
async def test_factual_f1_uses_reference_without_leaking_other_labels(
    tmp_path: Path,
) -> None:
    case = sample()
    contents: list[object] = [
        {"claims": ["A opened.", "B closed."]},
        {
            "statements": [
                {"statement": "A opened.", "reason": "yes", "verdict": 1},
                {"statement": "B closed.", "reason": "no", "verdict": 0},
            ]
        },
        {"claims": ["A opened."]},
        {"statements": [{"statement": "A opened.", "reason": "yes", "verdict": 1}]},
    ]
    bodies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode())
        assert "SECRET_GOLD" not in bodies[-1]
        return reply(contents[len(bodies) - 1])

    result = await score_product_metric(
        case,
        annotation(case),
        config(),
        tmp_path,
        metric="factual_correctness",
        reference="A opened.",
        transport=httpx.MockTransport(handler),
    )
    assert result["status"] == "measured" and result["score"] == 0.67
    assert result["requests"] == {"chat": 4, "embedding": 0}
    assert len(bodies) == 4 and result["reference_sha256"]
    with pytest.raises(FileExistsError):
        await score_product_metric(
            case,
            annotation(case),
            config(),
            tmp_path,
            metric="factual_correctness",
            reference="A opened.",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("sign", [1.0, -1.0])
@pytest.mark.parametrize("encoding", ["float", "base64"])
async def test_relevancy_uses_three_questions_two_embedding_calls_and_no_reference(
    tmp_path: Path, sign: float, encoding: str
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        assert "SECRET_REFERENCE" not in request.content.decode()
        assert "SECRET_GOLD" not in request.content.decode()
        if request.url.path.endswith("completions"):
            return reply({"question": "What happened?", "noncommittal": 0})
        body = json.loads(request.content)
        assert body["encoding_format"] == "base64"
        inputs = body["input"]
        batch = isinstance(inputs, list)
        values = [sign if batch else 1.0, 0.0]
        vector = (
            base64.b64encode(struct.pack("<2f", *values)).decode("ascii")
            if encoding == "base64"
            else values
        )
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "embed-test",
                "data": [
                    {
                        "object": "embedding",
                        "index": i,
                        "embedding": vector,
                    }
                    for i in range(len(inputs) if batch else 1)
                ],
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            },
        )

    case = sample()
    result = await score_product_metric(
        case,
        annotation(case),
        config(),
        tmp_path,
        metric="answer_relevancy",
        reference="SECRET_REFERENCE",
        embedding=EmbeddingConfig(
            "embed-test", "https://example.invalid/v1", "test-embedding-secret"
        ),
        transport=httpx.MockTransport(handler),
        embedding_transport=httpx.MockTransport(handler),
    )
    assert result["status"] == "measured" and result["score"] == sign
    assert result["requests"] == {"chat": 3, "embedding": 2}
    assert len(calls) == 5


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", ["http", "network", "empty", "truncated", "bad_flag"]
)
async def test_first_failure_stops_without_retry_or_zero_score(
    tmp_path: Path, failure: str
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if failure == "http":
            return httpx.Response(429, json={"error": {"message": "offline"}})
        if failure == "network":
            raise httpx.ConnectError("offline", request=request)
        return reply(
            {
                "question": "" if failure == "empty" else "What?",
                "noncommittal": 2 if failure == "bad_flag" else 0,
            },
            finish="length" if failure == "truncated" else "stop",
        )

    case = sample()
    result = await score_product_metric(
        case,
        annotation(case),
        config(),
        tmp_path,
        metric="answer_relevancy",
        embedding=EmbeddingConfig(
            "embed-test", "https://example.invalid/v1", "test-secret"
        ),
        transport=httpx.MockTransport(handler),
    )
    assert result["status"] == "unknown" and result["score"] is None
    assert calls == 1 and result["requests"]["embedding"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,status", [("pure_refusal", "not_applicable"), ("mixed", "unknown")]
)
async def test_nonfactual_response_routes_without_calls(
    tmp_path: Path, kind: str, status: str
) -> None:
    case = sample()
    result = await score_product_metric(
        case,
        annotation(case, kind),
        config(),
        tmp_path,
        metric="factual_correctness",
        reference="A opened.",
    )
    assert result["status"] == status and result["requests"] == {
        "chat": 0,
        "embedding": 0,
    }


@pytest.mark.asyncio
async def test_changed_input_rejected_before_writes(tmp_path: Path) -> None:
    case = sample()
    reviewed = annotation(case)
    case["target"] = "changed"
    with pytest.raises(ValueError):
        await score_product_metric(
            case,
            reviewed,
            RagasConfig("qwen3.7-plus", "https://example.invalid/v1", "secret"),
            tmp_path / "new",
            metric="factual_correctness",
            reference="A opened.",
        )
    assert not (tmp_path / "new").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", ["missing", "invalid_verdict", "boolean"])
async def test_factual_bad_verdict_stops_before_reference_decomposition(
    tmp_path: Path, fault: str
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return reply({"claims": ["A opened."]})
        return reply(
            {
                "statements": []
                if fault == "missing"
                else [
                    {
                        "statement": "A opened.",
                        "reason": "yes",
                        "verdict": True if fault == "boolean" else 2,
                    }
                ]
            }
        )

    case = sample()
    result = await score_product_metric(
        case,
        annotation(case),
        config(),
        tmp_path,
        metric="factual_correctness",
        reference="A opened.",
        transport=httpx.MockTransport(handler),
    )
    assert result["status"] == "unknown" and result["score"] is None
    assert calls == 2 and result["fatal"]


@pytest.mark.asyncio
async def test_cancellation_keeps_started_count_and_propagates(tmp_path: Path) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise asyncio.CancelledError

    case = sample()
    with pytest.raises(asyncio.CancelledError):
        await score_product_metric(
            case,
            annotation(case),
            config(),
            tmp_path,
            metric="factual_correctness",
            reference="A opened.",
            transport=httpx.MockTransport(handler),
        )
    result = json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))
    assert result["requests"]["chat"] == 1 and result["fatal"]
    assert result["status"] == "unknown"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid", ["zero", "nan", "inf", "malformed", "length", "index", "dimension"]
)
async def test_invalid_embedding_stops_without_batch_call(
    tmp_path: Path, invalid: str
) -> None:
    embeddings = 0

    def chat(request: httpx.Request) -> httpx.Response:
        return reply({"question": "What happened?", "noncommittal": 0})

    def embed(request: httpx.Request) -> httpx.Response:
        nonlocal embeddings
        embeddings += 1
        vector = {
            "zero": struct.pack("<2f", 0, 0),
            "nan": struct.pack("<2f", float("nan"), 1),
            "inf": struct.pack("<2f", float("inf"), 1),
            "length": b"123",
            "dimension": struct.pack("<f", 1)
            if embeddings == 2
            else struct.pack("<2f", 1, 0),
        }.get(invalid, struct.pack("<2f", 1, 0))
        encoded = (
            "!not-base64!"
            if invalid == "malformed"
            else base64.b64encode(vector).decode("ascii")
        )
        count = 1 if embeddings == 1 else 3
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": i + (invalid == "index"), "embedding": encoded}
                    for i in range(count)
                ]
            },
        )

    case = sample()
    result = await score_product_metric(
        case,
        annotation(case),
        config(),
        tmp_path,
        metric="answer_relevancy",
        transport=httpx.MockTransport(chat),
        embedding=EmbeddingConfig("embed-test", "https://example.invalid/v1", "secret"),
        embedding_transport=httpx.MockTransport(embed),
    )
    expected = 2 if invalid == "dimension" else 1
    assert embeddings == expected and result["requests"] == {
        "chat": 3,
        "embedding": expected,
    }
    assert result["failure"] == result["failure_category"] == "response_validation"
    assert result["status"] == "unknown" and result["fatal"]
