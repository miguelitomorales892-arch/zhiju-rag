"""第 6 章。只读公开原文，在本机观察消息、分包解析和流中断。"""

import asyncio
import json
from collections.abc import AsyncGenerator
from pathlib import Path
from uuid import uuid4

from zhiju.chat.citations import make_citations
from zhiju.chat.context import _messages
from zhiju.chat.runtime import ChatRuntime
from zhiju.chat.service import AnswerParser
from zhiju.chat.types import ChatEvent
from zhiju.knowledge_base.retrieval_types import SearchHit

APP = Path(__file__).resolve().parents[3] / "app"
QUESTION = "星桥网关收到 HTTP 401 也重试吗？"
PARTS = ['{"status":"ans', 'wered"}\n不自动重试【E', "1】。"]
SIMULATE_FAILURE = True


def show_messages() -> None:
    """手工挑一行作为候选，核对发给模型的 JSON 里还剩哪些字段。"""
    file = APP / "docs/examples/星桥网关运维手册.md"
    lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
    text = lines[11].rstrip("\r\n")
    start = len("".join(lines[:11]))
    row = SearchHit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        generation_id=uuid4(),
        upload_id=uuid4(),
        knowledge_base_id=uuid4(),
        filename=file.name,
        product_version="2.0",
        text=text,
        start_offset=start,
        end_offset=start + len(text),
        start_line=12,
        end_line=12,
        title_path=[],
        score=1.0,
    )
    citations = make_citations([row])
    messages = _messages(QUESTION, citations)
    for message in messages:
        print(type(message).__name__, message.type)
    data = json.loads(str(messages[1].content))
    print(data["question"])
    print(data["evidence"][0]["id"], data["evidence"][0]["text"])
    assert data["evidence"][0]["text"] == text


def parse_chunks() -> None:
    """同一个解析器保留上次尚未读完的状态头和编号。"""
    parser = AnswerParser()
    for part in PARTS:
        visible = parser.feed(part)
        print(repr(visible), parser.status)
    print("tail", repr(parser.finish()))


async def source() -> AsyncGenerator[ChatEvent]:
    """用同一个开头模拟中断或正常终止，不连接任何模型。"""
    yield ChatEvent("start", {"request_id": "demo"})
    yield ChatEvent("delta", {"text": "先检查"})
    if SIMULATE_FAILURE:
        raise ValueError("模拟内部异常")
    yield ChatEvent("done", {"status": "demo_finished"})


async def observe_delivery() -> None:
    """通过真实任务队列接收事件，即使模拟失败也释放资源。"""
    runtime = ChatRuntime()
    try:
        job = runtime.start(uuid4(), source())
        async for event in job.events():
            print(event.event, event.data)
    finally:
        await runtime.close()


if __name__ == "__main__":
    print("A 消息")
    show_messages()
    print("B 分包")
    parse_chunks()
    print("C 交付")
    asyncio.run(observe_delivery())
