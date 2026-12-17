"""重排服务边界：只接收索引和有限分数，不信任上游正文。"""

import json

import httpx
import pytest
from pydantic import SecretStr

from zhiju.model_gateway.rerank import RerankClient, RerankError
from zhiju.settings import Settings


def settings() -> Settings:
    return Settings(
        _env_file=None,
        rerank_base_url="https://rerank.example/api/v1",
        rerank_api_key=SecretStr("private-key"),
        rerank_model="qwen3.7-text-rerank",
    )


def test_rerank_validates_indices_and_restores_score_order() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path == "/api/v1/services/rerank/text-rerank/text-rerank"
        assert body["input"] == {"query": "问题", "documents": ["甲", "乙"]}
        assert body["parameters"]["top_n"] == 2
        return httpx.Response(
            200,
            json={
                "output": {
                    "results": [
                        {
                            "index": 0,
                            "relevance_score": 0.2,
                            "document": {"text": "伪造"},
                        },
                        {"index": 1, "relevance_score": 0.9},
                    ]
                },
                "usage": {"total_tokens": 12},
            },
        )

    with RerankClient(settings(), transport=httpx.MockTransport(respond)) as client:
        result = client.rerank("问题", ["甲", "乙"])
        assert result.ranking == [(1, 0.9), (0, 0.2)]
        assert result.usage == {"total_tokens": 12}
    assert client.closed


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"index": 0, "relevance_score": 1}],
        [{"index": 0, "relevance_score": 1}, {"index": 0, "relevance_score": 0}],
        [{"index": True, "relevance_score": 1}, {"index": 0, "relevance_score": 0}],
        [{"index": 2, "relevance_score": 1}, {"index": 0, "relevance_score": 0}],
        [{"index": 0, "relevance_score": "NaN"}, {"index": 1, "relevance_score": 0}],
    ],
)
def test_rerank_rejects_incomplete_or_invalid_results(rows: object) -> None:
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            json={"output": {"results": rows}},
        )
    )
    with RerankClient(settings(), transport=transport) as client:
        with pytest.raises(RerankError) as error:
            client.rerank("问题", ["甲", "乙"])
        assert error.value.code == "invalid_response"


def test_rerank_timeout_is_safe_and_no_response_body_is_exposed() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("private-key private document", request=request)

    with RerankClient(settings(), transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(RerankError) as error:
            client.rerank("问题", ["甲"])
        assert error.value.code == "timeout"
        assert "private" not in str(error.value)
        assert error.value.__suppress_context__


def test_rerank_empty_and_oversized_inputs_do_not_call_service() -> None:
    def unexpected(_: httpx.Request) -> httpx.Response:
        raise AssertionError("不应发送请求")

    with RerankClient(settings(), transport=httpx.MockTransport(unexpected)) as client:
        assert client.rerank("问题", []).ranking == []
        with pytest.raises(RerankError, match="输入"):
            client.rerank("问题", ["甲" * 5000])
