"""第 9 章。请求校验、候选排序和真实样例的证据预算，全部在本地完成。"""

from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import ValidationError
from zhiju.api.schemas.indexing import SearchRequest
from zhiju.chat.context import (
    ContextBudgetError,
    order_context_candidates,
    prepare_context,
)
from zhiju.knowledge_base.retrieval_types import SearchHit, SearchResult
from zhiju.settings import Settings

APP = Path(__file__).resolve().parents[3] / "app"
TOP_K_PROBE = 51
RERANK_STATUS = "applied"
REPEAT_SAME_ID = True
BUDGETS = [4096, 128]


def inspect_requests() -> None:
    """每次只覆盖一个字段，观察最先拒绝请求的位置。"""
    body = {
        "query": "重试上限",
        "knowledge_base_ids": [str(UUID(int=i)) for i in [1, 2]],
    }
    changes: list[dict[str, object]] = [
        {},
        {"top_k": TOP_K_PROBE},
        {"knowledge_base_ids": []},
        {"options": {"product_version": "2.0", "unknown_version": True}},
    ]
    for change in changes:
        try:
            request = SearchRequest.model_validate({**body, **change})
            print("通过", request.top_k, type(request.knowledge_base_ids[0]).__name__)
        except ValidationError as exc:
            error = exc.errors()[0]
            print("拒绝", error["loc"], error["type"])


def make_hit(
    text: str, filename: str = "demo.md", line: int = 1, start: int = 0
) -> SearchHit:
    """每次调用生成一文档、一代次、一片段的模拟身份。"""
    return SearchHit(
        chunk_id=uuid4(),
        document_id=uuid4(),
        generation_id=uuid4(),
        upload_id=uuid4(),
        knowledge_base_id=uuid4(),
        filename=filename,
        text=text,
        start_offset=start,
        end_offset=start + len(text),
        start_line=line,
        end_line=line,
        title_path=[],
        score=1.0,
        product_version="2.0",
        document_type="markdown",
    )


def compare_orders() -> None:
    """控制查询词，观察相同七条材料如何争夺前五个位置。"""
    rows = [
        replace(make_hit("alpha beta page" + str(i)), vector_rank=i, keyword_rank=i + 1)
        for i in range(1, 7)
    ]
    extra = replace(make_hit("alpha beta gamma delta"), vector_rank=7, keyword_rank=1)
    raw = SearchResult(
        [*rows, extra], "hybrid", "demo", {}, rerank_status=RERANK_STATUS
    )
    for query in ["alpha beta gamma delta", "alpha beta"]:
        ordered = order_context_candidates(raw, query)
        ranks = [row.vector_rank for row in ordered.results]
        print(ranks)
    print([row.vector_rank for row in raw.results])


def read_examples() -> list[SearchHit]:
    """保留此前行的换行，以读入文本的字符位置模拟片段偏移。"""
    files = [
        (APP / "docs/examples/星桥网关运维手册.md", 9),
        (APP / "backend/evaluation/examples/smoke/corpus/nova.md", 2),
    ]
    hits = []
    for file, line in files:
        lines = file.read_text(encoding="utf-8").splitlines(keepends=True)
        text = lines[line - 1].rstrip("\r\n")
        start = sum(len(row) for row in lines[: line - 1])
        hits.append(make_hit(text, file.name, line, start))
        print(file.name, start, start + len(text), len(text), len(text.encode("utf-8")))
    return hits


def compare_budgets() -> None:
    """隔离正文预算、去重、重编号和固定开销四种影响。"""
    # 只构造上下文函数实际读取的设置，完全不加载环境变量和配置文件。
    settings = Settings.model_construct(
        context_tokenizer_path=None,
        context_window_tokens=16384,
        llm_max_output_tokens=1024,
        context_max_tokens=4096,
    )
    hits = read_examples()
    question = "星桥网关 HTTP 503 和 Nova SDK 2.0 请求失败，各重试几次？"
    duplicate = hits[0] if REPEAT_SAME_ID else replace(hits[0], chunk_id=uuid4())
    for budget in BUDGETS:
        local = settings.model_copy(update={"context_max_tokens": budget})
        result = prepare_context([hits[0], duplicate, hits[1]], question, local)
        print("预算", budget, result.diagnostics["token_count_method"])
        print("dropped", result.diagnostics["dropped_duplicates"])
        print("truncated", result.diagnostics["truncated_fragments"])
        for citation in result.citations:
            print(citation.id, citation.filename, citation.start_line, citation.text)
        print("所选字节", [len(c.text.encode("utf-8")) for c in result.citations])
        print("正文估计", result.diagnostics["evidence_tokens_estimate"])
        print(result.messages[1].content)

    reverse = prepare_context([hits[1], hits[0]], question, settings)
    print("调换后", [(c.id, c.filename) for c in reverse.citations])
    assert reverse.citations[0].generation_id == hits[1].generation_id
    assert reverse.citations[0].chunk_id == hits[1].chunk_id

    small = settings.model_copy(update={"context_window_tokens": 2048})
    try:
        prepare_context(hits, "超" * 800, small)
    except ContextBudgetError as exc:
        print("故障", str(exc))


if __name__ == "__main__":
    print("A 请求校验")
    inspect_requests()
    print("B 排序变化")
    compare_orders()
    print("C 证据预算")
    compare_budgets()
