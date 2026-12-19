"""真实内存 Qdrant 校验幂等写入、代次过滤和维度边界。"""

from uuid import uuid4

import pytest
from qdrant_client import QdrantClient


def test_generation_store_is_idempotent_and_filtered() -> None:
    from zhiju.file_rag import vector_store

    assert hasattr(vector_store, "VectorStore")
    store = vector_store.VectorStore(QdrantClient(":memory:"), "test", 2)
    generation, other, point = uuid4(), uuid4(), uuid4()
    store.upsert(generation, [point], [[1.0, 0.0]])
    store.upsert(generation, [point], [[1.0, 0.0]])
    store.upsert(other, [uuid4()], [[1.0, 0.0]])
    assert store.count(generation) == 1
    assert [hit.id for hit in store.search([1.0, 0.0], [generation], 5)] == [point]
    assert store.search([1.0, 0.0], [], 5) == []
    store.delete(generation)
    assert store.count(generation) == 0
    with pytest.raises(vector_store.VectorStoreError):
        store.upsert(generation, [point], [[1.0]])


@pytest.mark.parametrize(
    "server_version,status", [("2.0.0", 200), (None, 200), ("1.20.0", 503)]
)
def test_client_rejects_unusable_version_and_closes(
    server_version: str | None, status: int
) -> None:
    from typing import Any
    from unittest.mock import patch

    import httpx
    from pydantic import SecretStr

    from zhiju.file_rag import vector_store
    from zhiju.settings import Settings

    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            status, json={"title": "qdrant", "version": server_version}
        )
    )

    def build_client(**kwargs: Any) -> QdrantClient:
        return QdrantClient(**kwargs, transport=transport)

    settings = Settings(
        _env_file=None,
        qdrant_url="https://qdrant.test",
        qdrant_api_key=SecretStr("test-only"),
    )
    with (
        patch.object(vector_store, "QdrantClient", side_effect=build_client),
        patch("qdrant_client.qdrant_remote.Thread"),
        patch.object(transport, "close", wraps=transport.close) as close,
    ):
        with pytest.raises(vector_store.VectorStoreError) as caught:
            vector_store.create_vector_client(settings)
        assert "test-only" not in str(caught.value)
        assert caught.value.__suppress_context__
        close.assert_called_once()


def test_version_probe_uses_configured_client_without_background_thread() -> None:
    from typing import Any
    from unittest.mock import patch

    import httpx
    from pydantic import SecretStr

    from zhiju.file_rag import vector_store
    from zhiju.settings import Settings

    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/":
            return httpx.Response(200, json={"title": "qdrant", "version": "1.20.0"})
        return httpx.Response(
            200, json={"result": {"exists": True}, "status": "ok", "time": 0.0}
        )

    def build_client(**kwargs: Any) -> QdrantClient:
        assert kwargs["trust_env"] is False
        return QdrantClient(**kwargs, transport=httpx.MockTransport(respond))

    settings = Settings(
        _env_file=None,
        qdrant_url="https://qdrant.test",
        qdrant_api_key=SecretStr("test-only"),
        qdrant_timeout_seconds=7,
    )
    with (
        patch.object(vector_store, "QdrantClient", side_effect=build_client),
        patch("qdrant_client.qdrant_remote.Thread") as thread,
    ):
        client = vector_store.create_vector_client(settings)
        try:
            assert client.collection_exists("test")
        finally:
            client.close()
        thread.assert_not_called()
    assert [request.url.path for request in requests] == [
        "/",
        "/collections/test/exists",
    ]
    assert all(request.headers["api-key"] == "test-only" for request in requests)
    assert all(request.extensions["timeout"]["read"] == 7 for request in requests)
