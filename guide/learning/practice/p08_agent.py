"""第 8 章。模拟只读工具与模型回复，运行真实决策校验和检索循环。"""

import asyncio
from collections.abc import Sequence
from uuid import UUID, uuid4

from zhiju.chat.deep import _decompose, iter_deep_search
from zhiju.chat.deep_planner import PlanDecision, _decision
from zhiju.chat.types import ChatRequest
from zhiju.file_rag.lexical import lexical_text
from zhiju.knowledge_base.retrieval_types import SearchHit, SearchResult
from zhiju.model_gateway.chat import ChatModelError
from zhiju.settings import Settings

PLANNER_REPLY = '{"facet":0,"term":"E604"}'
FIRST_PASSAGE = "upload error = E604. retry count = 3"


def check_coverage() -> None:
    """不同段各命中一个词，不能替代一段同时命中两个词。"""
    for passages in [
        ["网关工作正常", "连接超时为 5 秒"],
        ["网关连接超时为 5 秒"],
        ["网关连接超时未配置"],
    ]:
        facet = _decompose("网关的连接超时是多少")[0]
        facet.observe([set(lexical_text(text).split()) for text in passages])
        print(passages, facet.covered)


def inspect_decisions() -> None:
    """检查允许补查、主动停止、捏造词和下标越界四种回复。"""
    facets = ["upload error", "retry count"]
    for raw in [
        '{"facet":0,"term":"E604"}',
        '{"facet":null,"term":null}',
        '{"facet":0,"term":"E999"}',
        '{"facet":2,"term":"E604"}',
    ]:
        try:
            decision = _decision(raw, facets, [FIRST_PASSAGE], None)
            print(decision)
        except ChatModelError as exc:
            print("拒绝", str(exc))
    print("查询字节", len(("语" * 1600).encode("utf-8")))


def make_hit(text: str, library: UUID) -> SearchHit:
    """给单行模拟材料分配独立身份。循环中反复取到它时复用同一个对象。"""
    return SearchHit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        generation_id=uuid4(),
        upload_id=uuid4(),
        knowledge_base_id=library,
        filename="example.txt",
        text=text,
        start_offset=0,
        end_offset=len(text),
        start_line=1,
        end_line=1,
        title_path=[],
        score=1.0,
    )


async def replay_search() -> None:
    """仅用内存数据替代外部依赖，不接入真实授权、数据库或模型。"""
    library = uuid4()
    a = make_hit(FIRST_PASSAGE, library)
    b = make_hit("E604 requires restarting the queue.", library)
    request = ChatRequest("upload error? retry count?", [library], deep_search=True)
    settings = Settings.model_construct(retrieval_mode="keyword")

    async def check() -> None:
        assert (
            request.knowledge_base_ids == [a.knowledge_base_id] == [b.knowledge_base_id]
        )

    async def search(query: str) -> SearchResult:
        print("查词", query)
        chosen = b if query.endswith("E604") else a
        return SearchResult([chosen], "keyword", "demo", {})

    async def plan(facets: Sequence[str], result: SearchResult) -> PlanDecision:
        texts = [row.text for row in result.results]
        return _decision(PLANNER_REPLY, facets, texts, None)

    async for result, trace in iter_deep_search(request, settings, search, check, plan):
        reason = trace["stop_reason"]
        print(
            trace["rounds"],
            trace["tool_calls"],
            trace["planner_calls"],
            len(result.results),
            reason,
        )


if __name__ == "__main__":
    print("A 词项覆盖")
    check_coverage()
    print("B 规划校验")
    inspect_decisions()
    print("C 循环回放")
    asyncio.run(replay_search())
