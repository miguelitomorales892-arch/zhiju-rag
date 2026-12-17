import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import replace
from types import TracebackType
from typing import Self
from uuid import uuid4

import pytest
from langchain_core.messages import BaseMessage
from pydantic import SecretStr
from sqlalchemy import create_engine

from zhiju.chat import service
from zhiju.chat.citations import make_citations, validate_citations
from zhiju.chat.types import ChatRequest
from zhiju.knowledge_base import retrieval
from zhiju.knowledge_base.retrieval import SearchHit
from zhiju.knowledge_base.retrieval_types import DeepBudgetExceeded, SearchResult
from zhiju.model_gateway.chat import (
    ChatCircuit,
    ChatModelDelta,
    ChatModelError,
    current_chat_circuit,
)
from zhiju.settings import Settings


@pytest.mark.asyncio
@pytest.mark.parametrize("deep", [False, True])
async def test_open_circuit_skips_paid_retrieval(
    monkeypatch: pytest.MonkeyPatch, deep: bool
) -> None:
    circuit = ChatCircuit()
    with pytest.raises(ChatModelError, match="余额"), circuit.call():
        raise ChatModelError("余额", "payment_required")
    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(
        retrieval,
        "search_detailed",
        lambda *args, **kwargs: pytest.fail("检索仍被调用"),
    )
    engine = create_engine("sqlite://")
    try:
        with current_chat_circuit.set(circuit):
            stream = service.stream_answer(
                engine,
                Settings(_env_file=None),
                uuid4(),
                SecretStr("token"),
                ChatRequest("公开问题", [uuid4()], deep_search=deep),
            )
            assert (await anext(stream)).event == "start"
            with pytest.raises(ChatModelError) as caught:
                await anext(stream)
            assert caught.value.code == "circuit_open"
    finally:
        engine.dispose()


@pytest.mark.parametrize("deep", [False, True])
def test_target_budget_refusal_preserves_deep_stop_contract(
    monkeypatch: pytest.MonkeyPatch, deep: bool
) -> None:
    from zhiju.chat.budget import DeepBudget
    from zhiju.chat.target_guard import GuardedAnswer

    monkeypatch.setattr(DeepBudget, "reserve", lambda *args: None)
    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(
        retrieval,
        "search_detailed",
        lambda *args, **kwargs: SearchResult(
            [hit("timeout is 5 seconds.")], "vector", "test", {}
        ),
    )

    async def refused(*args: object, **kwargs: object) -> GuardedAnswer:
        raise DeepBudgetExceeded("request_budget")

    monkeypatch.setattr(service, "answer_with_target", refused)

    async def run() -> None:
        engine = create_engine("sqlite://")
        try:
            events = [
                event
                async for event in service.stream_answer(
                    engine,
                    Settings(_env_file=None, target_guard_enabled=True),
                    uuid4(),
                    SecretStr("token"),
                    ChatRequest("timeout", [uuid4()], deep_search=deep),
                )
            ]
            assert events[-1].data["status"] == "search_incomplete"
            assert events[-1].data["citation_ids"] == ["E1"]
            assert any(
                event.data.get("stop_reason") == "request_budget" for event in events
            )
        finally:
            engine.dispose()

    if deep:
        asyncio.run(run())
    else:
        with pytest.raises(DeepBudgetExceeded):
            asyncio.run(run())


def hit(text: str = "设置为5秒。") -> SearchHit:
    return SearchHit(
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        "指南.md",
        text,
        0,
        len(text),
        1,
        1,
        ["配置"],
        0.8,
    )


@pytest.mark.parametrize("failed", [False, True])
def test_target_extraction_failure_cannot_emit_a_successful_done(
    monkeypatch: pytest.MonkeyPatch,
    failed: bool,
) -> None:
    from zhiju.chat.budget import DeepBudget
    from zhiju.chat.target_guard import GuardedAnswer

    monkeypatch.setattr(DeepBudget, "reserve", lambda *args: None)
    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(
        retrieval,
        "search_detailed",
        lambda *args, **kwargs: SearchResult(
            [hit("A resembles B.")],
            "vector",
            "test",
            {},
        ),
    )

    async def extracted(*args: object, **kwargs: object) -> GuardedAnswer:
        if failed:
            raise ChatModelError("未能提取关系目标", "target_extraction_failed")
        return GuardedAnswer("insufficient_evidence", "本次未提取到可核验属性。")

    monkeypatch.setattr(service, "answer_with_target", extracted)

    async def run() -> None:
        engine = create_engine("sqlite://")
        events = []
        try:
            try:
                async for event in service.stream_answer(
                    engine,
                    Settings(_env_file=None, target_guard_enabled=True),
                    uuid4(),
                    SecretStr("token"),
                    ChatRequest("A相关的属性", [uuid4()]),
                ):
                    events.append(event)
            except ChatModelError as error:
                assert failed and error.code == "target_extraction_failed"
                assert not any(event.event in {"done", "delta"} for event in events)
            else:
                assert not failed
                assert events[-1].data["target_guard"] == "attribute_unresolved"
        finally:
            engine.dispose()

    asyncio.run(run())


def test_citations_keep_source_spans_and_reject_unknown_ids() -> None:
    original = hit("第一行\r\n第二行\r第三行")
    evidence = make_citations(
        [original, original, replace(hit(), text="a" * 7000, end_offset=7000)]
    )
    assert len(evidence) == 2
    assert sum(len(item.text) for item in evidence) == 6000
    assert evidence[-1].end_offset == len(evidence[-1].text)
    result = validate_citations("配置[E1]，其他[E99]", evidence)
    assert result.valid_ids == ["E1"] and result.invalid_ids == ["E99"]


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ('{"status":"answered"}\n设置为5秒。[E1]', "answered"),
        ('{"status":"answered"}\n设置为5秒。[E8]', "citation_invalid"),
        ('{"status":"answered"}\n设置为5秒。', "citation_invalid"),
        ('{"status":"needs_clarification"}\n请明确版本。', "needs_clarification"),
        ('{"status":"insufficient_evidence"}\n资料不足。', "insufficient_evidence"),
        (
            '{"status":"conflicting_evidence"}\n资料存在冲突。[E1]',
            "conflicting_evidence",
        ),
    ],
)
def test_answer_protocol_and_citation_status(
    monkeypatch: pytest.MonkeyPatch,
    output: str,
    expected: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 协议单测不连接数据库；真实日账本和拒绝外发另在PG集成测试验证。
    caplog.set_level("INFO", logger="zhiju.chat")
    from zhiju.chat.budget import DeepBudget

    monkeypatch.setattr(DeepBudget, "reserve", lambda *args: None)
    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(
        retrieval,
        "search_detailed",
        lambda *args, **kwargs: SearchResult([hit()], "vector", "test", {}),
    )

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
            assert messages[0].type == "system"
            assert "设置为5秒" not in str(messages[0].content)
            for character in output:
                yield ChatModelDelta(character)

    monkeypatch.setattr(service, "ChatModelClient", Model)

    async def run() -> None:
        engine = create_engine("sqlite://")
        try:
            events = [
                event
                async for event in service.stream_answer(
                    engine,
                    Settings(_env_file=None),
                    uuid4(),
                    SecretStr("token"),
                    ChatRequest("如何设置？", [uuid4()]),
                )
            ]
        finally:
            engine.dispose()
        assert events[-1].event == "done"
        assert events[-1].data["status"] == expected
        assert all(
            '"status"' not in str(event.data.get("text", ""))
            for event in events
            if event.event == "delta"
        )

    asyncio.run(run())
    import json

    records = [
        json.loads(record.message)
        for record in caplog.records
        if record.message.startswith("{") and "chat_finished" in record.message
    ]
    assert records and records[-1]["deep_search"] is False


def test_empty_retrieval_does_not_call_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(
        retrieval,
        "search_detailed",
        lambda *args, **kwargs: SearchResult([], "vector", "test", {}),
    )

    def forbidden(settings: Settings) -> None:
        raise AssertionError("Empty evidence must not invoke model")

    monkeypatch.setattr(service, "ChatModelClient", forbidden)

    async def run() -> None:
        engine = create_engine("sqlite://")
        try:
            events = [
                event
                async for event in service.stream_answer(
                    engine,
                    Settings(_env_file=None),
                    uuid4(),
                    SecretStr("token"),
                    ChatRequest("问题", [uuid4()]),
                )
            ]
            assert events[-1].data["status"] == "insufficient_evidence"
        finally:
            engine.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    "header",
    [
        '{"status":"invented"}\n',
        "not json\n",
        "x" * 2049,
        '{"status":"answered","extra":true}\n',
    ],
)
def test_protocol_rejects_invalid_header(header: str) -> None:
    parser = service.AnswerParser()
    with pytest.raises(service.AnswerProtocolError):
        parser.feed(header)


def test_stream_releases_text_before_split_labels_and_calculations() -> None:
    parser = service.AnswerParser()
    assert parser.feed('{"status":"answered"}\n每包六张【E') == "每包六张"
    assert parser.feed("1】，共 {{=3") == "[E1]，共 "
    assert parser.feed("*6}} 张{{E2") == "18 张"
    assert parser.feed("}}。模板 {{name}}") == "[E2]。模板 {{name}}"
    assert parser.finish() == ""


def test_model_labels_preserve_code_literals_across_chunks() -> None:
    code = "示例 `{{E1}}`\n```jinja\n{{E2}}\n```\n~~~\n【E3】\n~~~\n"
    response = '{"status":"answered"}\n' + code + "说明【E4】"
    for chunks in ([response], list(response)):
        parser = service.AnswerParser()
        answer = "".join(parser.feed(part) for part in chunks) + parser.finish()
        assert answer == code + "说明[E4]"


def test_each_deep_query_is_ordered_before_merge_without_extra_calls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from collections.abc import Awaitable

    from zhiju.chat.budget import DeepBudget
    from zhiju.chat.deep import _merge
    from zhiju.chat.deep_planner import PlanDecision

    batches = [
        SearchResult(
            [
                replace(hit(f"q{q} rerank first"), vector_rank=9, rerank_rank=1),
                replace(hit(f"q{q} rerank second"), vector_rank=8, rerank_rank=2),
                replace(hit(f"q{q} vector first"), vector_rank=1, rerank_rank=3),
            ],
            "hybrid",
            f"q{q}",
            {},
            rerank_status="applied",
        )
        for q in range(2)
    ]
    calls: list[str] = []

    def search(*args: object, **kwargs: object) -> SearchResult:
        calls.append(str(args[3]))
        return batches[len(calls) - 1]

    async def steps(
        request: ChatRequest,
        settings: Settings,
        search: Callable[[str], Awaitable[SearchResult]],
        check: Callable[[], Awaitable[None]],
        plan: Callable[[Sequence[str], SearchResult], Awaitable[PlanDecision]],
    ) -> AsyncIterator[tuple[SearchResult, dict[str, object]]]:
        first, second = await search("q0"), await search("q1")
        assert first.results[:2] == [batches[0].results[0], batches[0].results[2]]
        assert second.results[:2] == [batches[1].results[0], batches[1].results[2]]
        merged = _merge([first, second], "hybrid")
        assert merged.results[:4] == [
            first.results[0],
            second.results[0],
            first.results[1],
            second.results[1],
        ]
        yield merged, {"stop_reason": "request_budget", "unresolved": ["q"]}

    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(DeepBudget, "reserve", lambda *args: None)
    monkeypatch.setattr(retrieval, "search_detailed", search)
    monkeypatch.setattr(service, "iter_deep_search", steps)

    async def run() -> None:
        engine = create_engine("sqlite://")
        try:
            events = [
                event
                async for event in service.stream_answer(
                    engine,
                    Settings(_env_file=None),
                    uuid4(),
                    SecretStr("test"),
                    ChatRequest("q", [uuid4()], deep_search=True),
                )
            ]
            assert events[-1].data["status"] == "search_incomplete"
        finally:
            engine.dispose()

    asyncio.run(run())
    assert calls == ["q0", "q1"]
