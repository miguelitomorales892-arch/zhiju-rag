"""词项与融合契约；真实服务的分词和统计另行隔离验证。"""

import os
from contextlib import closing
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient

from zhiju.file_rag.fusion import fuse_ranks
from zhiju.file_rag.lexical import lexical_text
from zhiju.file_rag.vector_store import VectorHit, VectorStore


def test_lexical_terms_preserve_technical_identifiers_and_chinese() -> None:
    terms = lexical_text(
        "连接超时 ERR_AUTH_401 retry_delay_seconds /etc/zhiju/app.yaml v2.10.3 C++ C#"
    ).split()
    assert {
        "连接",
        "接超",
        "超时",
        "err_auth_401",
        "retry_delay_seconds",
        "/etc/zhiju/app.yaml",
        "v2.10.3",
        "c++",
        "c#",
    }.issubset(terms)
    assert "err_auth_403" not in terms
    assert lexical_text("ERR_AUTH_401") == lexical_text("err_auth_401")
    assert lexical_text(" ！？ 😀") == ""


def test_rrf_deduplicates_each_lane_and_has_stable_ties() -> None:
    a, b, c = UUID(int=1), UUID(int=2), UUID(int=3)
    result = fuse_ranks(
        [VectorHit(a, 0.9), VectorHit(a, 0.8), VectorHit(b, 0.7)],
        [VectorHit(c, 10), VectorHit(b, 9)],
    )
    assert [item.id for item in result] == [b, a, c]
    assert result[0].score == pytest.approx(2 / 62)
    assert result[1].score == pytest.approx(1 / 61)
    assert result[0].vector_rank == result[0].keyword_rank == 2


def test_keyword_store_filters_and_deletes_the_same_points() -> None:
    url = os.environ.get("ZHIJU_TEST_QDRANT_URL")
    if not url:
        pytest.skip("自定义分词必须使用显式隔离的Qdrant服务")
    assert url.startswith("http://127.0.0.1:")
    with closing(
        QdrantClient(
            url=url,
            api_key=os.environ["ZHIJU_TEST_QDRANT_KEY"],
            trust_env=False,
            check_compatibility=False,
        )
    ) as client:
        store = VectorStore(client, "test_" + uuid4().hex, 2)
        a, b, g1, g2 = (UUID(int=n) for n in range(1, 5))
        with patch.object(
            client, "create_payload_index", wraps=client.create_payload_index
        ) as create_index:
            store.upsert(g1, [a], [[1.0, 0.0]], texts=["错误码 ERR_AUTH_401 需要登录"])
            store.upsert(g2, [b], [[1.0, 0.0]], texts=["错误码 ERR_AUTH_403 禁止访问"])
            create_index.assert_called_once()
        assert store.keyword_count(g1) == 1
        assert [hit.id for hit in store.search_keywords("ERR_AUTH_401", [g1], 5)] == [a]
        assert store.search_keywords("错误码", [], 5) == []
        store.delete(g1)
        assert store.search_keywords("ERR_AUTH_401", [g1], 5) == []
        client.delete_collection(store.collection)


def test_generation_carries_immutable_search_metadata() -> None:
    from zhiju.api.schemas.indexing import IndexRequest
    from zhiju.db.models import IndexGeneration

    assert {"product_version", "document_type", "lexical_version"}.issubset(
        IndexGeneration.__table__.columns.keys()
    )
    assert IndexRequest(product_version="2.1").product_version == "2.1"
