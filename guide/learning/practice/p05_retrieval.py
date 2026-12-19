"""第 5 章。教学版 BM25、项目分词与融合、离线重排和入口校验。"""

import json
from math import log
from uuid import UUID

import httpx
from pydantic import SecretStr, ValidationError
from zhiju.api.schemas.indexing import SearchRequest
from zhiju.file_rag.fusion import fuse_ranks
from zhiju.file_rag.lexical import lexical_text
from zhiju.file_rag.vector_store import VectorHit
from zhiju.model_gateway.rerank import RerankClient
from zhiju.settings import Settings


def score_terms() -> None:
    """逐项演算词频与段长。真实项目使用 Qdrant 全文查询。"""
    passages = {
        "A": "http 401 auth login",
        "B": "http 503 retry up to three",
        "C": "http 200 is a normal response from gateway",
    }
    corpus = {name: text.split() for name, text in passages.items()}
    n = len(corpus)
    average = sum(len(doc) for doc in corpus.values()) / n
    for name, doc in corpus.items():
        score = 0.0
        for term in ["http", "401"]:
            count = doc.count(term)
            df = sum(1 for other in corpus.values() if term in other)
            idf = log(1 + (n - df + 0.5) / (df + 0.5))
            length = 1.2 * (1 - 0.75 + 0.75 * len(doc) / average)
            part = idf * count * 2.2 / (count + length)
            score += part
            print(name, term, "df", df, "count", count, "add", round(part, 4))
        print("score", name, round(score, 4))


def inspect_tokens() -> None:
    """检查完整标识符、子项、汉字组合和空结果。"""
    s = "连接超时 ERR_AUTH_401 v2.10.3"
    print(s)
    print(lexical_text(s))
    print(lexical_text("ERR_AUTH_401") == lexical_text("err_auth_401"))
    print(repr(lexical_text("!?")))


def combine_lanes() -> None:
    """验证重复 ID 只计一次，以及并列按 ID 排序。"""
    a, b, c = [UUID(int=i) for i in (1, 2, 3)]
    vector = [VectorHit(a, 0.9), VectorHit(a, 0.8), VectorHit(b, 0.7)]
    keyword = [VectorHit(c, 10), VectorHit(b, 9)]
    for h in fuse_ranks(vector, keyword):
        print(h.id.int, h.vector_rank, h.keyword_rank, round(h.score, 6))


def compare_rerank() -> None:
    """只信任重排结果中的合法索引和分数，用它们重排原始候选。"""
    settings = Settings(
        _env_file=None,
        app_env="test",
        postgres_db="demo",
        postgres_user="demo",
        postgres_password=SecretStr("unused"),
        rerank_base_url="https://rerank.example/api/v1",
        rerank_api_key=SecretStr("demo-only"),
        rerank_model="demo",
        rerank_proxy_url=None,
    )
    documents = ["503 最多重试 3 次", "401 不自动重试"]

    def respond(request: httpx.Request) -> httpx.Response:
        print("input", json.loads(request.content)["input"])
        rows = [
            {"index": 0, "relevance_score": 0.2, "document": {"text": "伪造"}},
            {"index": 1, "relevance_score": 0.9},
        ]
        return httpx.Response(200, json={"output": {"results": rows}})

    with RerankClient(settings, transport=httpx.MockTransport(respond)) as client:
        result = client.rerank("401 能重试吗", documents)
        for index, score in result.ranking:
            print(index, score, documents[index])


def validate_options() -> None:
    """只校验入口数据，不把检索请求发给服务。"""
    base = {
        "query": "HTTP 401",
        "knowledge_base_ids": ["00000000-0000-4000-8000-000000000001"],
    }
    cases: list[dict[str, object]] = [
        {"options": {"mode": "keyword", "product_version": "v2.0"}},
        {"top_k": 0},
        {"options": {"product_version": "v2.0", "unknown_version": True}},
    ]
    for change in cases:
        try:
            req = SearchRequest.model_validate(base | change)
            print(req.options.mode, req.options.product_version, req.top_k)
        except ValidationError as exc:
            error = exc.errors()[0]
            print(error["loc"], error["type"])


if __name__ == "__main__":
    print("5.2 逐词计算")
    score_terms()
    print("A 分词")
    inspect_tokens()
    print("B 融合")
    combine_lanes()
    print("C 重排")
    compare_rerank()
    print("D 入口校验")
    validate_options()
