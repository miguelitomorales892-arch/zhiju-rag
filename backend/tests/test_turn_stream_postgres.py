"""验证正常 SSE 入口真实使用私有改写/记忆，并保留原单轮的隔离语义。"""

import json
from collections.abc import AsyncIterator
from types import TracebackType
from typing import Self
from uuid import UUID

import pytest
from langchain_core.messages import BaseMessage
from qdrant_client import QdrantClient
from test_documents_postgres import UploadContext
from test_indexing_postgres import enqueue
from test_indexing_postgres import index_context as _index_context
from test_indexing_postgres import upload_context as _upload_context

from zhiju.chat import service
from zhiju.knowledge_base import indexing
from zhiju.model_gateway.chat import ChatModelDelta
from zhiju.settings import Settings

upload_context = _upload_context
index_context = _index_context


def test_multiturn_uses_user_questions_and_current_owner_memories(
    index_context: tuple[UploadContext, QdrantClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    c, _ = index_context
    generation = enqueue(c, b"# timeout\nTimeout is 37 seconds.")
    indexing.process_index(c.engine, c.settings, UUID(str(generation["id"])))
    prompts: list[str] = []

    class Model:
        def __init__(self, settings: Settings) -> None:
            pass

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(
            self,
            kind: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> None:
            pass

        async def stream(
            self, messages: list[BaseMessage]
        ) -> AsyncIterator[ChatModelDelta]:
            prompts.append(str(messages[-1].content))
            yield ChatModelDelta('{"status":"answered"}\n模拟错答 999 秒 [E1]。')

    monkeypatch.setattr(service, "ChatModelClient", Model)

    def new(owner: dict[str, str]) -> str:
        response = c.client.post("/conversations", headers=owner, json={})
        assert response.status_code == 201
        return str(response.json()["id"])

    def ask(
        owner: dict[str, str], question: str, conversation: str | None
    ) -> dict[str, object]:
        response = c.client.post(
            "/chat/stream",
            headers=owner,
            json={
                "question": question,
                "knowledge_base_ids": [str(c.kb)],
                "conversation_id": conversation,
            },
        )
        assert response.status_code == 200 and "event: done" in response.text
        done: dict[str, object] = json.loads(response.text.rsplit("data: ", 1)[1])
        return done

    first, second, outsider = new(c.member), new(c.member), new(c.other)
    assert (
        ask(c.member, "记住：我的工作环境是 Linux", first)["status"] == "memory_notice"
    )
    assert ask(c.member, "星桥客户端的超时怎么配置？", second)["status"] == "answered"
    assert "Linux" in prompts[-1]
    assert ask(c.member, "它默认是多少？", second)["status"] == "answered"
    parsed = json.loads(prompts[-1])
    assert parsed["question"] == "它默认是多少？"
    reference = parsed["user_context"]["reference_context"]
    assert reference["status"] == "candidate"
    assert reference["user_questions"] == ["星桥客户端的超时怎么配置？"]
    assert "星桥客户端" in reference["retrieval_query"]
    assert "resolved_question" not in parsed["user_context"]
    assert "999" not in prompts[-1]
    history = c.client.get("/conversations/" + second, headers=c.member).json()["turns"]
    assert (
        history[-1]["question"] == "它默认是多少？"
        and "星桥客户端" in history[-1]["retrieval_question"]
    )
    assert history[-1]["citations"][0]["generation_id"] == str(generation["id"])
    assert ask(c.other, "星桥客户端的超时怎么配置？", outsider)["status"] == "answered"
    assert "Linux" not in prompts[-1]
    assert ask(c.member, "星桥客户端的超时怎么配置？", None)["status"] == "answered"
    assert "user_context" not in json.loads(prompts[-1])
    assert ask(c.member, "总结全库资料", None)["status"] == "needs_clarification"
    response = c.client.post(
        "/chat/stream",
        headers=c.other,
        json={
            "question": "越权",
            "knowledge_base_ids": [str(c.kb)],
            "conversation_id": second,
        },
    )
    assert "event: error" in response.text and "Linux" not in response.text
