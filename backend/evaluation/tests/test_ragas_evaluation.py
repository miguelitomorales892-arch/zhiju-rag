"""使用真实Ragas组件和离线HTTP响应验证集成，不调用外部模型。"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from evaluation.ragas_evaluation import RagasConfig, score_faithfulness


def sample() -> dict[str, Any]:
    return {
        "question": "What happened?",
        "target": "A opened. B closed.",
        "evidence": [{"id": "E1", "text": "A opened."}],
        "gold": False,
        "human_labels": "SECRET_GOLD",
    }


def config() -> RagasConfig:
    return RagasConfig(
        model="qwen3.7-plus",
        base_url="https://example.invalid/v1",
        api_key="test-secret",
    )


def reply(content: object, *, finish: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "offline",
            "object": "chat.completion",
            "created": 0,
            "model": "qwen3.7-plus",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": finish,
                    "message": {"role": "assistant", "content": json.dumps(content)},
                }
            ],
            "usage": {"prompt_tokens": 30, "completion_tokens": 20, "total_tokens": 50},
        },
    )


@pytest.mark.asyncio
async def test_official_pipeline_keeps_partial_score_and_hides_gold(
    tmp_path: Path,
) -> None:
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        assert "SECRET_GOLD" not in request.content.decode()
        assert body["enable_thinking"] is False and body["max_tokens"] == 4096
        if len(bodies) == 1:
            return reply({"statements": ["A opened.", "B closed."]})
        return reply(
            {
                "statements": [
                    {"statement": "A opened.", "reason": "explicit", "verdict": 1},
                    {"statement": "B closed.", "reason": "absent", "verdict": 0},
                ]
            }
        )

    result = await score_faithfulness(
        sample(), config(), tmp_path / "case", transport=httpx.MockTransport(handler)
    )
    assert result["score"] == 0.5 and result["supported"] is False
    assert result["failure"] is None and len(bodies) == 2
    assert result["implementation"] == "ragas-0.4.3/collections.Faithfulness"
    with pytest.raises(FileExistsError):
        await score_faithfulness(
            sample(),
            config(),
            tmp_path / "case",
            transport=httpx.MockTransport(handler),
        )
    assert len(bodies) == 2
    assert "test-secret" not in "".join(
        p.read_text(encoding="utf-8") for p in (tmp_path / "case").iterdir()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind", ["http", "bad_json", "truncated", "empty", "network", "response_shape"]
)
async def test_first_stage_failures_never_retry_or_become_zero(
    tmp_path: Path, kind: str
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if kind == "http":
            return httpx.Response(429, json={"error": {"message": "rate limit"}})
        if kind == "network":
            raise httpx.ConnectError("offline failure", request=request)
        if kind == "response_shape":
            return httpx.Response(200, json=[])
        if kind == "bad_json":
            return reply("not a structured object")
        return reply(
            {"statements": [] if kind == "empty" else ["A opened."]},
            finish="length" if kind == "truncated" else "stop",
        )

    result = await score_faithfulness(
        sample(), config(), tmp_path / "case", transport=httpx.MockTransport(handler)
    )
    assert result["score"] is None and result["supported"] is None
    assert result["failure"] and calls == 1
    assert result["fatal"] is (kind in ("http", "network"))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["missing", "bad_verdict"])
async def test_invalid_nli_output_is_unknown(tmp_path: Path, kind: str) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return reply({"statements": ["A opened.", "B closed."]})
        statements = [{"statement": "A opened.", "reason": "explicit", "verdict": 1}]
        if kind == "bad_verdict":
            statements.append(
                {"statement": "B closed.", "reason": "unknown", "verdict": 2}
            )
        return reply({"statements": statements})

    result = await score_faithfulness(
        sample(), config(), tmp_path / "case", transport=httpx.MockTransport(handler)
    )
    assert result["score"] is None and result["failure"] and calls == 2
