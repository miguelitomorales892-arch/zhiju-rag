"""同步检索和问答线程复用同一应用的连接，不共享请求级状态。"""

import asyncio
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from zhiju.api.dependencies import RuntimeSettings
from zhiju.main import create_app
from zhiju.model_gateway.embeddings import EmbeddingClient
from zhiju.model_gateway.rerank import RerankClient
from zhiju.settings import Settings


def test_reuse_transport_until_shutdown_without_reusing_headers_or_cookies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        _env_file=None,
        embedding_base_url="https://model.example/v1",
        embedding_model="embedding",
        embedding_api_key=SecretStr("embed"),
        embedding_dimensions=2,
        embedding_timeout_seconds=13,
        rerank_base_url="https://model.example/v2",
        rerank_model="ranker",
        rerank_api_key=SecretStr("rank"),
        rerank_timeout_seconds=3,
    )
    app = create_app(settings)
    transports: list[httpx.HTTPTransport] = []

    def respond(
        transport: httpx.HTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        transports.append(transport)
        assert "Cookie" not in request.headers
        if request.url.path.endswith("/embeddings"):
            assert request.headers["Authorization"] == "Bearer embed"
            assert request.extensions["timeout"]["read"] == 13
            return httpx.Response(
                200,
                headers={"Set-Cookie": "session=private; Path=/"},
                json={"data": [{"index": 0, "embedding": [1, 2]}]},
            )
        assert request.headers["Authorization"] == "Bearer rank"
        assert request.extensions["timeout"]["read"] == 3
        return httpx.Response(
            200, json={"output": {"results": [{"index": 0, "relevance_score": 1}]}}
        )

    @app.get("/embed")
    def embed(snapshot: RuntimeSettings) -> None:
        with EmbeddingClient(snapshot) as client:
            client.embed_query("问题")

    @app.get("/rank")
    async def rank(snapshot: RuntimeSettings) -> None:
        def run() -> None:
            with RerankClient(snapshot) as client:
                client.rerank("问题", ["文档"])

        await asyncio.to_thread(run)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    with (
        patch(
            "zhiju.model_gateway.configuration.get_effective_settings",
            return_value=settings,
        ),
        patch.object(httpx.HTTPTransport, "close", autospec=True) as close,
    ):
        with TestClient(app) as client:
            for path in ("/embed", "/rank", "/embed"):
                assert client.get(path).status_code == 200
            assert len(transports) == 3 and len(set(transports)) == 1
            close.assert_not_called()
        close.assert_called_once_with(transports[0])
