import json

import httpx
import pytest
from pydantic import SecretStr

from zhiju.model_gateway.embeddings import EmbeddingClient, EmbeddingError
from zhiju.settings import Settings


def embedding_settings() -> Settings:
    return Settings(
        _env_file=None,
        embedding_base_url="https://embedding.example/v1",
        embedding_api_key=SecretStr("test-secret"),
        embedding_model="test-model",
        embedding_dimensions=2,
    )


@pytest.mark.parametrize(
    "status,code", [(401, "credentials"), (429, "rate_limited"), (400, "unsupported")]
)
def test_embedding_failures_identify_actionable_cause(status: int, code: str) -> None:
    with EmbeddingClient(
        embedding_settings(),
        transport=httpx.MockTransport(
            lambda request: httpx.Response(status, text="PRIVATE")
        ),
    ) as client:
        with pytest.raises(EmbeddingError) as error:
            client.embed_query("public")
    assert error.value.code == code
    assert "PRIVATE" not in str(error.value)


def test_embeddings_restore_index_order_and_batch_requests() -> None:
    sizes: list[int] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert str(request.url) == "https://embedding.example/v1/embeddings"
        assert body["dimensions"] == 2
        assert body["model"] == "test-model"
        assert body["encoding_format"] == "float"
        sizes.append(len(body["input"]))
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": index, "embedding": [float(text), 1.0]}
                    for index, text in reversed(list(enumerate(body["input"])))
                ]
            },
        )

    with EmbeddingClient(
        embedding_settings(), transport=httpx.MockTransport(respond)
    ) as client:
        assert client.embed_documents([str(i) for i in range(23)]) == [
            [float(i), 1.0] for i in range(23)
        ]
        assert client.embed_query("7") == [7.0, 1.0]
        assert client.embed_documents([]) == []
    assert sizes == [10, 10, 3, 1]


@pytest.mark.parametrize(
    "data",
    [
        [],
        [{"index": 1, "embedding": [1, 2]}],
        [{"index": 0, "embedding": [1]}],
        [{"index": 0, "embedding": [True, 2]}],
        [{"index": 0, "embedding": ["1", 2]}],
        [{"index": 0, "embedding": [0, 0]}],
        [{"index": False, "embedding": [1, 2]}],
    ],
)
def test_embedding_rejects_malformed_vectors(data: object) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": data})

    with EmbeddingClient(
        embedding_settings(), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(EmbeddingError):
            client.embed_query("public input")


@pytest.mark.parametrize(
    "content", [b'{"data":[{"index":0,"embedding":[NaN,1]}]}', b"not json"]
)
def test_embedding_rejects_invalid_json_and_nonfinite(content: bytes) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=content)

    with EmbeddingClient(
        embedding_settings(), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(EmbeddingError):
            client.embed_query("public input")


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://secret@example.com",
        "https://example.com?key=secret",
        "https://example.com/#secret",
    ],
)
def test_embedding_rejects_unsafe_url(url: str) -> None:
    settings = embedding_settings()
    settings.embedding_base_url = url
    with pytest.raises(EmbeddingError):
        EmbeddingClient(settings)


def test_embedding_redacts_upstream_errors_and_validates_input() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="private-document test-secret")

    with EmbeddingClient(
        embedding_settings(), transport=httpx.MockTransport(respond)
    ) as client:
        for text in ("hello", "", "x" * 4097):
            with pytest.raises(EmbeddingError) as error:
                client.embed_query(text)
            assert "test-secret" not in str(error.value)
            assert "private-document" not in str(error.value)


def test_pre_s04_settings_load_but_adapter_requires_credentials() -> None:
    with pytest.raises(EmbeddingError):
        EmbeddingClient(Settings(_env_file=None))


def test_empty_dimension_env_does_not_break_pre_s04_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBEDDING_DIMENSIONS", "")
    settings = Settings(_env_file=None)
    with pytest.raises(EmbeddingError):
        EmbeddingClient(settings)


def test_duplicate_indices_and_transport_failure_are_rejected() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 0, "embedding": [1, 2]},
                    {"index": 0, "embedding": [3, 4]},
                ]
            },
        )

    with EmbeddingClient(
        embedding_settings(), transport=httpx.MockTransport(respond)
    ) as client:
        with pytest.raises(EmbeddingError):
            client.embed_documents(["first", "second"])

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("secret input")

    with EmbeddingClient(
        embedding_settings(), transport=httpx.MockTransport(timeout)
    ) as client:
        with pytest.raises(EmbeddingError) as error:
            client.embed_query("input")
        assert "secret" not in str(error.value)
    with pytest.raises(EmbeddingError):
        client.embed_query("closed")
