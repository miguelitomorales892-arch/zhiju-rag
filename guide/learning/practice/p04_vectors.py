"""第 4 章。手算余弦，操作内存向量库，检查模型回包。"""

import json
from math import hypot
from uuid import UUID, uuid5

import httpx
from pydantic import SecretStr
from qdrant_client import QdrantClient
from zhiju.file_rag.vector_store import VectorStore
from zhiju.model_gateway.embeddings import EmbeddingClient, EmbeddingError
from zhiju.settings import Settings


def compare_directions() -> None:
    """先沿横轴观察方向相同、正交和斜向三个情况。"""
    q = (1.0, 0.0)
    for point in [(1, 0), (0, 1), (0.8, 0.6), (3, 0)]:
        dot = sum(a * b for a, b in zip(q, point, strict=True))
        print(point, dot / (hypot(*q) * hypot(*point)))


def trace_cosine() -> None:
    """把点积展开，核对分子与长度乘积。"""
    q = (3, 4)
    for row in [(6, 8), (3, 0), (-4, 3), (-3, -4)]:
        dot = 0
        for x, y in zip(q, row, strict=True):
            print("part", x, y, x * y)
            dot += x * y
        length_product = hypot(*q) * hypot(*row)
        print(row, "dot", dot, "cos", dot / length_product)


def search_generations() -> None:
    """重复写第一代，再用四份白名单测试可见性。"""
    g1, g2 = UUID(int=1), UUID(int=2)
    a, b, c = uuid5(g1, "0"), uuid5(g1, "1"), uuid5(g2, "0")
    names = {a: "A", b: "B", c: "C"}
    client = QdrantClient(":memory:")
    try:
        store = VectorStore(client, "lesson04", 2)
        for _ in range(2):
            store.upsert(g1, [a, b], [[1.0, 0.0], [0.0, 1.0]])
        store.upsert(g2, [c], [[0.8, 0.6]])
        print("G1 count", store.count(g1))
        for allowed in ([g1], [g2], [], [g1, g2]):
            hits = store.search([1.0, 0.0], allowed, 5)
            print([(names[h.id], round(h.score, 3)) for h in hits])
    finally:
        client.close()


def inspect_embedding_reply() -> None:
    """由本地函数构造两次响应，先调换返回顺序，再制造重复编号。"""
    settings = Settings(
        _env_file=None,
        app_env="test",
        postgres_db="demo",
        postgres_user="demo",
        postgres_password=SecretStr("unused"),
        embedding_base_url="https://embedding.example/v1",
        embedding_api_key=SecretStr("demo-only"),
        embedding_model="demo",
        embedding_dimensions=2,
        embedding_proxy_url=None,
    )
    rows: list[dict[str, object]] = [
        {"index": 1, "embedding": [0, 1]},
        {"index": 0, "embedding": [1, 0]},
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        print("input", json.loads(request.content)["input"])
        return httpx.Response(200, json={"data": rows})

    with EmbeddingClient(settings, transport=httpx.MockTransport(respond)) as model:
        print("ordered", model.embed_documents(["HTTP 503", "HTTP 401"]))
        rows[1]["index"] = 1
        try:
            model.embed_documents(["HTTP 503", "HTTP 401"])
        except EmbeddingError as error:
            print("rejected", error.code)
            assert error.code == "invalid_response"
        else:
            raise AssertionError("重复编号不能通过校验")


if __name__ == "__main__":
    print("先看方向")
    compare_directions()
    print("再拆点积")
    trace_cosine()
    print("内存向量库")
    search_generations()
    print("模拟向量服务")
    inspect_embedding_reply()
