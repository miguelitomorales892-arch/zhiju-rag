"""AI 面试专题。离线演示 LCEL、输出校验、分词和名次融合。"""

import asyncio
from uuid import UUID

from langchain_core.documents import Document
from langchain_core.messages import AIMessageChunk
from langchain_core.prompt_values import PromptValue
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.runnables import RunnableLambda
from langsmith import tracing_context
from pydantic import ValidationError
from zhiju.chat.clarification import Clarification
from zhiju.file_rag.fusion import fuse_ranks
from zhiju.file_rag.lexical import lexical_text
from zhiju.file_rag.vector_store import VectorHit

QUESTION = "如何处理 E604？"
SOURCES = ["网关 A 的超时为 5 秒", "网关 B 由值班组维护"]
KEYWORD_SCORE = 8.0


def last_content(messages: PromptValue) -> str:
    """只看模板产生的最后一条消息，便于观察不同输入。"""
    last = messages.to_messages()[-1]
    return str(last.content)


async def inspect_chain() -> None:
    """用本地函数接替模型，观察同一条链的单次、批量、流与事件。"""
    prompt = ChatPromptTemplate.from_messages(
        [("system", "只用资料答题"), ("human", "问题 {q}\n资料 {doc}")]
    )
    doc = Document(page_content="E604 需重启队列", metadata={"id": "E1"})
    show = RunnableLambda(last_content)
    chain = prompt | show
    payload = {"q": QUESTION, "doc": doc.page_content}
    print(chain.invoke(payload))
    print((AIMessageChunk(content="重启") + AIMessageChunk(content="队列")).text)
    print(type(prompt.invoke(payload)).__name__, type(chain).__name__)
    print(chain.batch([payload, {**payload, "q": "谁需重启？"}]))
    print(list(chain.stream(payload)))
    try:
        chain.invoke({"q": payload["q"]})
    except KeyError as exc:
        print("缺少 doc", "doc" in str(exc))
    async for event in chain.astream_events(payload, version="v2"):
        print(event["event"], event["name"], len(event["parent_ids"]))


def validate_choices() -> None:
    """分别检查对象结构与逐字来源，不能从通过校验推断具体属性。"""
    examples = [
        '{"attribute":"超时","options":["网关 A","网关 a"]}',
        '{"attribute":"超时","options":["网关 A","网关 C"]}',
        '{"attribute":"超时","options":["网关 A","网关 B"]}',
    ]
    for text in examples:
        try:
            item = Clarification.model_validate_json(text)
        except ValidationError as exc:
            print("结构失败", exc.errors()[0]["msg"])
            continue
        try:
            item.validate_sources(SOURCES)
        except ValueError as exc:
            print("来源失败", str(exc))
            continue
        print("两层通过", item.options)


def compare_ranks() -> None:
    """有意让同一 ID 连续出现两次，观察单路去重后的融合顺序。"""
    print(lexical_text("连接超时 API_V2/E604"))
    vector = [
        VectorHit(UUID(int=i), score) for i, score in [(1, 0.9), (1, 0.8), (2, 0.6)]
    ]
    keyword = [
        VectorHit(UUID(int=i), score) for i, score in [(2, KEYWORD_SCORE), (3, 6.0)]
    ]
    ranked = fuse_ranks(vector, keyword)
    for row in ranked:
        print(row.id.int, row.vector_rank, row.keyword_rank, round(row.score, 5))


if __name__ == "__main__":
    print("A 模板、调用与事件")
    with tracing_context(enabled=False):
        asyncio.run(inspect_chain())
    print("B 结构和来源")
    validate_choices()
    print("C 词法和融合")
    compare_ranks()
