"""预算必须覆盖真实序列化提示词，截断后引用仍为原文前缀。"""

import json
from dataclasses import replace

import pytest
from test_chat_service import hit

from zhiju.chat import context
from zhiju.chat.context import ContextBudgetError, prepare_context
from zhiju.file_rag.token_budget import TokenCounter
from zhiju.knowledge_base.retrieval_types import SearchResult
from zhiju.settings import Settings


def test_pdf_rows_recover_retrieved_header_without_crossing_pages_or_gaps() -> None:
    header = replace(
        hit("指标 | 数量\n小计"),
        filename="日报.pdf",
        document_type="pdf",
        title_path=["PDF · 第 2 页"],
        end_line=2,
    )
    row = replace(
        header,
        chunk_id=hit().chunk_id,
        text="小计 | 12",
        start_offset=8,
        end_offset=15,
        start_line=2,
    )
    other = replace(
        row,
        chunk_id=hit().chunk_id,
        title_path=["PDF · 第 3 页"],
        text="小计 | 13",
        start_offset=15,
        end_offset=22,
    )
    gap = replace(
        row, chunk_id=hit().chunk_id, text="总计 | 44", start_offset=30, end_offset=37
    )
    prepared = prepare_context(
        [row, other, header, gap], "数量？", Settings(_env_file=None)
    )
    first, second, third = prepared.citations
    assert first.text == "指标 | 数量\n小计 | 12"
    assert (first.start_offset, first.end_offset, first.start_line, first.end_line) == (
        0,
        15,
        1,
        2,
    )
    assert second.text == other.text and third.text == gap.text
    assert (
        json.loads(str(prepared.messages[-1].content))["evidence"][0]["location"]
        == header.title_path[-1]
    )


def test_pdf_supplements_keep_applicable_header_and_separate_page_citations() -> None:
    header = replace(
        hit("限室内使用\n型号    上限    单位\n"),
        filename="手册.pdf",
        document_type="pdf",
        title_path=["PDF · 第 7 页"],
        end_line=2,
    )
    row = replace(
        header,
        chunk_id=hit().chunk_id,
        text="Z8    28    mA",
        start_offset=header.end_offset,
        end_offset=header.end_offset + len("Z8    28    mA"),
        start_line=3,
        end_line=3,
    )
    continuation = replace(
        row,
        chunk_id=hit().chunk_id,
        title_path=["PDF · 第 8 页"],
        text="Z9    32    mA\nZ10    48    mA",
        start_offset=100,
        end_offset=100 + len("Z9    32    mA\nZ10    48    mA"),
        start_line=6,
        end_line=7,
    )
    unrelated = replace(
        continuation, chunk_id=hit().chunk_id, title_path=["PDF · 第 10 页"]
    )
    other = replace(header, chunk_id=hit().chunk_id, generation_id=hit().generation_id)
    prepared = prepare_context(
        [row],
        "Z9 上限？",
        Settings(_env_file=None),
        pdf_neighbours=[continuation, header, other, unrelated],
    )
    first, second = prepared.citations
    assert first.text == header.text + row.text
    assert (first.start_offset, first.end_offset) == (0, row.end_offset)
    assert second.text == continuation.text
    assert second.title_path == continuation.title_path
    assert second.start_offset == continuation.start_offset


def test_preceding_pdf_chunks_cannot_displace_the_ranked_row() -> None:
    header = replace(hit("列" * 900), document_type="pdf", title_path=["PDF · 第 1 页"])
    middle = replace(header, chunk_id=hit().chunk_id, start_offset=900, end_offset=1800)
    row = replace(
        header,
        chunk_id=hit().chunk_id,
        start_offset=1800,
        end_offset=1806,
        text="乙组四十公斤",
    )
    prepared = prepare_context(
        [row],
        "乙组？",
        Settings(_env_file=None, context_max_tokens=4096),
        pdf_neighbours=[header, middle],
    )
    (citation,) = prepared.citations
    assert citation.text == row.text and citation.start_offset == row.start_offset
    assert citation.chunk_id == row.chunk_id


def test_context_deduplicates_overlap_and_prefers_distinct_documents() -> None:
    first = hit("A" * 200)
    overlapping = replace(
        first, chunk_id=hit().chunk_id, start_offset=20, end_offset=220
    )
    other = hit("另一来源包含有效补充。")
    prepared = prepare_context(
        [first, overlapping, other], "问题", Settings(_env_file=None)
    )
    assert [item.document_id for item in prepared.citations] == [
        first.document_id,
        other.document_id,
    ]
    assert prepared.diagnostics["dropped_duplicates"] == 1


def test_token_budget_truncates_real_source_and_accounts_for_json() -> None:
    source = hit('中文😀"\\\n' * 1000)
    settings = Settings(_env_file=None, context_max_tokens=128)
    prepared = prepare_context([source], "原文中怎么写？", settings)
    assert len(prepared.citations) == 1
    citation = prepared.citations[0]
    assert source.text.startswith(citation.text)
    assert citation.end_offset == source.start_offset + len(citation.text)
    counter = TokenCounter()
    assert counter.count(citation.text) <= 128
    full_count = sum(
        counter.count(str(message.content)) for message in prepared.messages
    )
    assert (
        full_count + 256 + settings.llm_max_output_tokens
        <= settings.context_window_tokens
    )
    assert prepared.diagnostics["input_tokens_estimate"] == full_count
    assert prepared.diagnostics["truncated_fragments"] == 1


def test_links_use_visible_mentions_without_inferring_a_relation() -> None:
    prepared = prepare_context(
        [
            hit("检修交给“岭南”小组，接口编号为 HX-30。"),
            hit("岭南小组只负责核对，使用“HX-3”。"),
            hit("旧批次 HX-30 的接头已停产。"),
        ],
        "该联系谁？",
        Settings(_env_file=None),
    )
    body = json.loads(str(prepared.messages[-1].content))
    assert body["shared_mentions"] == {"岭南": ["E1", "E2"], "HX-30": ["E1", "E3"]}
    assert prepared.diagnostics["input_tokens_estimate"] == sum(
        TokenCounter().count(str(m.content)) for m in prepared.messages
    )


def test_truncated_or_unselected_text_cannot_link_evidence() -> None:
    prepared = prepare_context(
        [hit("计划单编号为 RX-79。"), hit("文本" * 120 + " RX-79")],
        "编号？",
        Settings(_env_file=None, context_max_tokens=128),
    )
    body = json.loads(str(prepared.messages[-1].content))
    assert "shared_mentions" not in body
    assert "RX-79" not in prepared.citations[-1].text


def test_question_is_not_silently_truncated_to_fit() -> None:
    with pytest.raises(ContextBudgetError):
        prepare_context(
            [hit()], "问题" * 4096, Settings(_env_file=None, context_window_tokens=2048)
        )


def test_reference_history_is_budgeted_whole_and_never_silently_truncated() -> None:
    question = "那当前版本的默认值是多少？"
    history = ["客户端版本 v1.0 的约束：" + "保留限制条件。" * 70]
    reference = {
        "status": "candidate",
        "user_questions": history,
        "retrieval_query": history[0] + "\n追问：" + question,
    }
    user_context: dict[str, object] = {"reference_context": reference}
    settings = Settings(_env_file=None)
    baseline = prepare_context([], question, settings)
    prepared = prepare_context([], question, settings, user_context=user_context)
    body = json.loads(str(prepared.messages[-1].content))
    assert body["question"] == question
    assert body["user_context"]["reference_context"] == reference
    counter = TokenCounter(settings.context_tokenizer_path)
    complete_input_tokens = sum(
        counter.count(str(message.content)) for message in prepared.messages
    )
    baseline_input_tokens = sum(
        counter.count(str(message.content)) for message in baseline.messages
    )
    assert prepared.diagnostics["input_tokens_estimate"] == complete_input_tokens
    assert complete_input_tokens > baseline_input_tokens
    # 同一窗口足够容纳原问，但容不下完整历史；不能悄悄删掉历史限制后继续。
    window = max(2048, baseline_input_tokens + settings.llm_max_output_tokens + 256)
    limited = settings.model_copy(update={"context_window_tokens": window})
    assert prepare_context([], question, limited).messages == baseline.messages
    with pytest.raises(ContextBudgetError, match="问题与固定提示词超过上下文预算"):
        prepare_context([], question, limited, user_context=user_context)


def test_context_empty_stays_empty_and_retains_five_fragment_limit() -> None:
    settings = Settings(_env_file=None)
    assert prepare_context([], "问题", settings).citations == []
    prepared = prepare_context(
        [hit(f"不同证据 {i}") for i in range(8)], "问题", settings
    )
    assert len(prepared.citations) == 5


def test_full_window_truncation_rechecks_nonmonotonic_evidence_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class NonmonotonicCounter:
        method = "test_nonmonotonic"
        fingerprint = None

        def __init__(self, path: object = None) -> None:
            pass

        def count(self, text: str) -> int:
            # 合并后的完整正文很省token，截断前缀却可能解开原来的BPE合并。
            if text and set(text) == {"a"}:
                return 64 if len(text) == 512 else len(text) * 2
            return len(text)

        def prefix(self, text: str, budget: int) -> str:
            return text if self.count(text) <= budget else text[: budget // 2]

    monkeypatch.setattr(context, "TokenCounter", NonmonotonicCounter)
    monkeypatch.setattr(context, "_prompt", lambda: "system")
    source = replace(hit("a" * 512), filename="f" * 300)
    settings = Settings(
        _env_file=None, context_max_tokens=128, context_window_tokens=2048
    )
    prepared = prepare_context([source], "q" * 200, settings)
    counter = NonmonotonicCounter()
    assert prepared.citations
    assert sum(counter.count(item.text) for item in prepared.citations) <= 128
    assert (
        sum(counter.count(str(message.content)) for message in prepared.messages)
        + 256
        + 1024
        <= 2048
    )


def test_complementary_sections_survive_document_diversification() -> None:
    first = replace(hit("设备类型说明"), vector_rank=1, rerank_rank=1)
    second = replace(
        first,
        chunk_id=hit().chunk_id,
        text="不同类型的归档规则",
        start_offset=100,
        end_offset=109,
        vector_rank=3,
        rerank_rank=3,
    )
    bridge = replace(hit("项目使用的设备"), vector_rank=2, rerank_rank=2)
    rest = [replace(hit(f"资料{i}"), vector_rank=i, rerank_rank=i) for i in range(4, 9)]
    hits = [first, bridge, second, *rest]
    result = SearchResult(hits, "hybrid", "query", {}, rerank_status="applied")
    ordered = context.order_context_candidates(result)
    prepared = prepare_context(
        ordered.results,
        "归档规则是什么？",
        Settings(_env_file=None),
        candidate_order_strategy=context.INTERLEAVED_DOCUMENT_ORDER,
    )
    assert {first.chunk_id, second.chunk_id, bridge.chunk_id} <= {
        citation.chunk_id for citation in prepared.citations
    }
    assert len(prepared.citations) == 5


def test_query_coverage_keeps_a_distinct_object_among_repeated_rules() -> None:
    hits = [
        replace(
            hit(f"年度清洗周期和温度规则第{i}页"), vector_rank=i, keyword_rank=i + 1
        )
        for i in range(1, 7)
    ]
    mapping = replace(hit("东区温室采用循环管路。"), vector_rank=7, keyword_rank=1)
    result = SearchResult(
        [*hits, mapping], "hybrid", "req", {}, rerank_status="applied"
    )
    ordered = context.order_context_candidates(result, "东区温室的清洗周期和温度？")
    assert ordered.results[0] is hits[0]
    assert mapping in ordered.results[:5]
    assert result.results == [*hits, mapping]


def test_candidate_order_retains_bridge_document_and_best_rerank_chunk() -> None:
    hits = [
        replace(hit(f"source {i}"), rerank_rank=i + 1, vector_rank=i + 2)
        for i in range(6)
    ]
    hits[-1] = replace(hits[-1], vector_rank=1)
    second_chunk = replace(
        hits[-1],
        chunk_id=hit().chunk_id,
        rerank_rank=7,
        vector_rank=2,
        text="same document second chunk",
    )
    outsider = hit("not a returned authorized hit")
    result = SearchResult(
        hits + [second_chunk],
        "hybrid",
        "query",
        {},
        candidates=[outsider],
        rerank_status="applied",
    )
    ordered = context.order_context_candidates(result)
    assert ordered.results[:2] == [hits[0], hits[-1]]
    assert ordered.results[-1] is second_chunk
    assert {h.chunk_id for h in ordered.results} == {h.chunk_id for h in result.results}
    assert all(any(h is old for old in result.results) for h in ordered.results)
    prepared = prepare_context(ordered.results, "bridge?", Settings(_env_file=None))
    assert hits[-1].document_id in {c.document_id for c in prepared.citations}
    assert ordered.candidates is result.candidates


@pytest.mark.parametrize(
    "status,with_vector",
    [("disabled", True), ("fallback_timeout", True), ("applied", False)],
)
def test_candidate_order_preserves_inapplicable_search(
    status: str, with_vector: bool
) -> None:
    hits = [
        replace(hit(), vector_rank=2 if with_vector else None),
        replace(hit(), vector_rank=1 if with_vector else None),
    ]
    result = SearchResult(
        hits, "vector" if with_vector else "keyword", "query", {}, rerank_status=status
    )
    assert context.order_context_candidates(result) is result


def test_interleaved_context_still_respects_token_character_and_fragment_limits() -> (
    None
):
    hits = [
        replace(hit(str(i) * 7000), rerank_rank=i + 1, vector_rank=8 - i)
        for i in range(8)
    ]
    result = SearchResult(hits, "hybrid", "query", {}, rerank_status="applied")
    settings = Settings(_env_file=None, context_max_tokens=128)
    prepared = prepare_context(
        context.order_context_candidates(result).results, "q", settings
    )
    assert len(prepared.citations) <= 5
    assert sum(len(c.text) for c in prepared.citations) <= 6000
    token_count = prepared.diagnostics["evidence_tokens_estimate"]
    assert isinstance(token_count, int) and token_count <= 128
    for citation in prepared.citations:
        source = next(h for h in hits if h.chunk_id == citation.chunk_id)
        assert source.text.startswith(citation.text)


def test_debug_preview_uses_same_order_but_preserves_provider_results(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import create_engine

    from zhiju.api.routes import indexing
    from zhiju.api.schemas.indexing import SearchRequest
    from zhiju.db.models import User
    from zhiju.knowledge_base import retrieval

    hits = [
        replace(hit(f"doc {i}"), rerank_rank=i + 1, vector_rank=6 - i) for i in range(6)
    ]
    hits[1] = replace(
        hits[1],
        document_id=hits[0].document_id,
        generation_id=hits[0].generation_id,
        start_offset=40,
        end_offset=45,
    )
    result = SearchResult(hits, "hybrid", "query", {}, rerank_status="applied")
    calls = 0

    def search(*args: object, **kwargs: object) -> SearchResult:
        nonlocal calls
        calls += 1
        return result

    monkeypatch.setattr(retrieval, "search_detailed", search)
    settings = Settings(_env_file=None)
    engine = create_engine("sqlite://")
    try:
        response = indexing.debug_search(
            SearchRequest(query="q", knowledge_base_ids=[hits[0].knowledge_base_id]),
            User(id=hits[0].document_id),
            engine,
            settings,
        )
    finally:
        engine.dispose()
    expected = prepare_context(
        context.order_context_candidates(result).results,
        "q",
        settings,
        candidate_order_strategy=context.INTERLEAVED_DOCUMENT_ORDER,
    )
    assert [item["chunk_id"] for item in response.context_preview] == [
        c.chunk_id for c in expected.citations
    ]
    assert [item.chunk_id for item in response.results] == [
        h.chunk_id for h in hits[:5]
    ]
    assert (
        response.context["candidate_order_strategy"]
        == context.INTERLEAVED_DOCUMENT_ORDER
    )
    assert calls == 1
