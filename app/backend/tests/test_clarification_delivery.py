"""验证澄清交付、自然补问及流式协议，使用项目的真实模型适配器。"""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine

from zhiju import main
from zhiju.api.dependencies import get_current_user, get_runtime_settings
from zhiju.chat import observation, private_store, service, turns
from zhiju.chat.budget import DeepBudget
from zhiju.chat.clarification import Clarification
from zhiju.chat.types import ChatEvent, ChatRequest
from zhiju.core.errors import UnauthenticatedError
from zhiju.db.models import User
from zhiju.knowledge_base import retrieval
from zhiju.knowledge_base.retrieval_types import SearchHit, SearchResult
from zhiju.model_gateway.chat import ChatModelClient, ChatModelError
from zhiju.settings import Settings

EVIDENCE = (
    "合成技术规范，仅用于评测，不描述真实产品。当前范围的开关说明仅规定："
    "查询默认状态时必须给出功能名称与部署档位。此摘录没有列出任何具体功能开关，"
    "也没有提供任何默认启用值。"
)
ORIGINAL_BODY = (
    "请提供要查询默认启用状态的**功能名称**和**部署档位**；当前证据仅说明："
    "查询默认状态时必须给出功能名称与部署档位 [E1]，未列出具体功能开关或默认启用值，"
    "因此无法判断“它”现在是否默认启用。"
)


def output(options: list[str], body: str = ORIGINAL_BODY) -> str:
    return (
        json.dumps(
            {
                "status": "needs_clarification",
                "clarification": {
                    "attribute": "功能名称与部署档位",
                    "options": options,
                },
            },
            ensure_ascii=False,
        )
        + "\n"
        + body
    )


def frame(text: str = "", finish: str | None = None, *, usage: bool = False) -> bytes:
    return (
        "data: "
        + json.dumps(
            {
                "id": "test-completion",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "deepseek-flash",
                "choices": []
                if usage
                else [
                    {
                        "index": 0,
                        "delta": {"content": text},
                        "finish_reason": finish,
                    }
                ],
                "usage": {
                    "prompt_tokens": 980,
                    "completion_tokens": 88,
                    "total_tokens": 1068,
                }
                if usage
                else None,
            },
            ensure_ascii=False,
        )
        + "\n\n"
    ).encode()


@dataclass
class DeliveryBoundary:
    engine: Engine
    text: str = field(default_factory=lambda: output(["合成技术规范"]))
    evidence: str = EVIDENCE
    finish: str | None = "stop"
    http_status: int = 200
    network_failure: bool = False
    calls: int = 0
    tail_usage_read: bool = False
    closed: bool = False
    events: list[ChatEvent] = field(default_factory=list)


class ProviderStream(httpx.AsyncByteStream):
    """每个字符单独分包，尾usage只能在业务完整消费供应商流后取得。"""

    def __init__(self, boundary: DeliveryBoundary) -> None:
        self.boundary = boundary

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for character in self.boundary.text:
            yield frame(character)
        if self.boundary.network_failure:
            raise httpx.ReadError("test transport interrupted")
        if self.boundary.finish is not None:
            yield frame(finish=self.boundary.finish)
        self.boundary.tail_usage_read = True
        yield frame(usage=True)
        yield b"data: [DONE]\n\n"

    async def aclose(self) -> None:
        self.boundary.closed = True


@pytest.fixture
def boundary(monkeypatch: pytest.MonkeyPatch) -> Iterator[DeliveryBoundary]:
    probe = DeliveryBoundary(create_engine("sqlite://"))

    def search(*args: object, **kwargs: object) -> SearchResult:
        text = probe.evidence
        hit = SearchHit(
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
            "guide.txt",
            text,
            0,
            len(text),
            1,
            1,
            [],
            0.8,
        )
        return SearchResult([hit] if text else [], "vector", "delivery-test", {})

    def respond(request: httpx.Request) -> httpx.Response:
        probe.calls += 1
        assert request.url.host == "model.example"
        if probe.http_status != 200:
            return httpx.Response(
                probe.http_status, json={"error": {"message": "test"}}
            )
        return httpx.Response(
            200,
            stream=ProviderStream(probe),
            headers={"content-type": "text/event-stream"},
        )

    def model(settings: Settings) -> ChatModelClient:
        return ChatModelClient(settings, transport=httpx.MockTransport(respond))

    # PostgreSQL授权/账本及检索是外部边界，解析/引用/流完整性均保留真实实现。
    monkeypatch.setattr(service, "validate_access", lambda *args: None)
    monkeypatch.setattr(DeepBudget, "reserve", lambda *args: None)
    monkeypatch.setattr(retrieval, "search_detailed", search)
    monkeypatch.setattr(service, "ChatModelClient", model)
    try:
        yield probe
    finally:
        probe.engine.dispose()


def model_settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_base_url="https://model.example",
        llm_api_key=SecretStr("test-only-key"),
        llm_model="deepseek-flash",
        target_guard_enabled=False,
    )


async def collect(boundary: DeliveryBoundary) -> dict[str, object]:
    async for event in service.stream_answer(
        boundary.engine,
        model_settings(),
        uuid4(),
        SecretStr("test-token"),
        ChatRequest(
            "那它现在默认启用吗？", [uuid4()], reference_status="scope_changed"
        ),
    ):
        boundary.events.append(event)
        if event.event == "done":
            assert boundary.tail_usage_read
    return boundary.events[-1].data


@pytest.mark.parametrize("conversation", [False, True])
@pytest.mark.parametrize("grounded", [False, True])
def test_http_delivery_and_saved_turn_keep_recovery_separate_from_failure(
    boundary: DeliveryBoundary,
    monkeypatch: pytest.MonkeyPatch,
    conversation: bool,
    grounded: bool,
) -> None:
    """实际HTTP路由、运行器、编排及模型适配；仅替换鉴权/存储/检索外部边界。"""
    saved: list[dict[str, object]] = []
    boundary.text = output(["合成技术规范" if grounded else "旧范围隐私对象"])

    def finish(*args: object, **kwargs: object) -> None:
        saved.append(
            {
                "status": args[4],
                "answer": args[5],
                "target_context": args[7] if len(args) > 7 else None,
            }
        )

    monkeypatch.setattr(
        main, "create_database_engine", lambda settings: boundary.engine
    )
    monkeypatch.setattr(observation, "persist_trace", lambda *args: None)
    monkeypatch.setattr(turns, "validate_access", lambda *args: None)
    monkeypatch.setattr(private_store, "validate_turn", lambda *args: None)
    monkeypatch.setattr(
        private_store,
        "begin_turn",
        lambda *args: private_store.PreparedTurn(
            uuid4(), ["旧范围隐私对象的开关默认启用吗？"], [], True, None
        ),
    )
    monkeypatch.setattr(private_store, "finish_turn", finish)
    app = main.create_app(model_settings())
    app.dependency_overrides[get_current_user] = lambda: User(
        id=uuid4(), username="test", is_active=True, is_admin=False
    )
    app.dependency_overrides[get_runtime_settings] = model_settings
    with TestClient(app) as client:
        response = client.post(
            "/chat/stream",
            headers={"Authorization": "Bearer test-token"},
            json={
                "question": "那它现在默认启用吗？",
                "knowledge_base_ids": [str(uuid4())],
                "conversation_id": str(uuid4()) if conversation else None,
            },
        )
    assert response.status_code == 200 and boundary.calls == 1
    assert "event: delta" not in response.text
    assert "旧范围隐私对象" not in response.text
    terminal = json.loads(response.text.rsplit("data: ", 1)[1])
    if grounded:
        assert response.text.count("event: done") == 1
        assert "event: error" not in response.text
        assert terminal["status"] == "needs_clarification"
        assert terminal["clarification_recovery"] == "insufficient_candidates"
        assert terminal["answer"] == ORIGINAL_BODY
        assert terminal["citation_ids"] == ["E1"] and "target_context" not in terminal
    else:
        assert response.text.count("event: error") == 1
        assert "event: done" not in response.text
        assert terminal["code"] == "model_response_invalid"
    if conversation:
        assert len(saved) == 1 and saved[0]["target_context"] is None
        assert saved[0]["status"] == ("needs_clarification" if grounded else "failed")
        assert saved[0]["answer"] == (terminal["answer"] if grounded else "")
    else:
        assert saved == []


@pytest.mark.parametrize("options", [[], ["合成技术规范"]], ids=["zero", "one-title"])
def test_incomplete_candidates_deliver_safe_open_question_after_full_stream(
    boundary: DeliveryBoundary, caplog: pytest.LogCaptureFixture, options: list[str]
) -> None:
    caplog.set_level("INFO", logger="zhiju.chat")
    boundary.text = output(options)
    done = asyncio.run(collect(boundary))
    assert done["status"] == "needs_clarification"
    assert done["clarification_recovery"] == "insufficient_candidates"
    assert done["answer"] == ORIGINAL_BODY
    assert "合成技术规范" not in str(done["answer"])
    assert done["citation_ids"] == ["E1"]
    assert "target_context" not in done
    assert not any(event.event == "delta" for event in boundary.events)
    assert done["usage"] == {
        "input_tokens": 980,
        "output_tokens": 88,
        "total_tokens": 1068,
    }
    assert boundary.calls == 1 and boundary.closed
    logs = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    assert any(
        r.get("clarification_recovery") == "insufficient_candidates" for r in logs
    )


@pytest.mark.parametrize("options", [[], ["合成技术规范"]])
@pytest.mark.parametrize("body", ["", " \n", "请查询不存在的来源 [E99]。"])
def test_recovery_rejects_empty_body_or_invalid_citation(
    boundary: DeliveryBoundary, options: list[str], body: str
) -> None:
    boundary.text = output(options, body)
    with pytest.raises(service.AnswerProtocolError):
        asyncio.run(collect(boundary))
    assert not any(event.event in {"delta", "done"} for event in boundary.events)
    assert boundary.calls == 1


@pytest.mark.parametrize(
    "options", [["旧范围隐私对象"], ["合成技术规范", "旧范围隐私对象"]]
)
def test_unavailable_candidate_sources_never_become_open_success(
    boundary: DeliveryBoundary, options: list[str]
) -> None:
    boundary.text = output(options)
    with pytest.raises(service.AnswerProtocolError, match="来源"):
        asyncio.run(collect(boundary))
    assert not any(event.event in {"delta", "done"} for event in boundary.events)


@pytest.mark.parametrize(
    "failure", ["missing-stop", "length", "network", "http", "empty-stream"]
)
def test_recovery_never_hides_transport_failure_or_retries(
    boundary: DeliveryBoundary, failure: str
) -> None:
    if failure == "missing-stop":
        boundary.finish = None
    elif failure == "length":
        boundary.finish = "length"
    elif failure == "network":
        boundary.network_failure = True
    elif failure == "http":
        boundary.http_status = 429
    else:
        boundary.text = ""
    with pytest.raises(ChatModelError):
        asyncio.run(collect(boundary))
    assert boundary.calls == 1
    assert not any(event.event in {"delta", "done"} for event in boundary.events)


@pytest.mark.parametrize(
    "header",
    [
        "not json",
        '{"status":"answered","clarification":{"attribute":"x","options":[]}}',
        '{"status":"needs_clarification","clarification":{"attribute":"x","options":"x"}}',
        '{"status":"needs_clarification","clarification":{"attribute":"x","options":[1]}}',
        '{"status":"needs_clarification","clarification":{"attribute":"","options":[]}}',
        '{"status":"needs_clarification","clarification":{"attribute":"x","options":[],"extra":1}}',
        '{"status":"needs_clarification","clarification":{"attribute":"x","options":["a","A"]}}',
        '{"status":"needs_clarification","clarification":{"attribute":"x","options":["a","b","c","d","e"]}}',
    ],
)
def test_other_malformed_metadata_remains_protocol_error(header: str) -> None:
    with pytest.raises(service.AnswerProtocolError):
        service.AnswerParser().feed(header + "\n不要显示此正文。")


def test_open_body_without_metadata_remains_natural(boundary: DeliveryBoundary) -> None:
    boundary.text = '{"status":"needs_clarification"}\n' + ORIGINAL_BODY
    done = asyncio.run(collect(boundary))
    assert done["answer"] == ORIGINAL_BODY
    assert done["citation_ids"] == ["E1"]
    assert "clarification_recovery" not in done and "target_context" not in done
    assert any(event.event == "delta" for event in boundary.events)


@pytest.mark.parametrize(
    "header",
    [
        '{"status":"needs_clarification"} ',
        '\r\n{\n  "status": "needs_clarification"\n}\r\n',
        '{"status":"needs_clarification","clarification":null}\n',
    ],
)
def test_status_boundary_is_independent_of_line_breaks(
    boundary: DeliveryBoundary, header: str
) -> None:
    question = "要查询哪一个发布渠道？"
    boundary.text = header + question
    done = asyncio.run(collect(boundary))
    assert done["status"] == "needs_clarification"
    assert done["answer"] == question
    assert (
        "".join(str(e.data["text"]) for e in boundary.events if e.event == "delta")
        == question
    )


@pytest.mark.parametrize(
    ("source", "status"), [("E1", "answered"), ("E9", "citation_invalid")]
)
def test_compact_answer_before_status_keeps_citations_and_stream(
    boundary: DeliveryBoundary, source: str, status: str
) -> None:
    boundary.evidence = "每个抽屉有三层。"
    answer = f"每个抽屉有三层 [{source}]。\n\n2 × 3 = **6 层**。"
    boundary.text = json.dumps({"answer": answer, "status": "answered"})
    done = asyncio.run(collect(boundary))
    assert done["status"] == status
    assert done["answer"] == answer
    assert (
        "".join(str(e.data["text"]) for e in boundary.events if e.event == "delta")
        == done["answer"]
    )


def test_compact_answer_renders_calculation_and_selected_sources_once(
    boundary: DeliveryBoundary,
) -> None:
    boundary.evidence = "每张纸最多排六枚标签，不足一张也按整张算。"
    boundary.text = json.dumps(
        {
            "sources": ["E1", "E1"],
            "answer": "每张最多六枚，印 19 枚需要 {{=ceil(19/6)}} 张。",
            "status": "answered",
        }
    )
    done = asyncio.run(collect(boundary))
    assert done["answer"] == "每张最多六枚，印 19 枚需要 4 张。 [E1]"
    assert done["citation_ids"] == ["E1"]
    assert (
        "".join(str(e.data["text"]) for e in boundary.events if e.event == "delta")
        == done["answer"]
    )
    assert boundary.calls == 1


@pytest.mark.parametrize(
    "output",
    [
        '{"answer":"已记录。","sources":["E1"]}',
        '{"status":"answered","content":"已记录。 [E1]"}',
        '{"answer":"已记录。 [E1]","clarification":null}',
        '{"status":"answered","clarification":{}}\n已记录。 [E1]',
        '{"status":"answered","clarification":{"attribute":"","options":[]}}\n已记录。 [E1]',
        '{"status":"answered"}\n{"answer":"已记录。","sources":"E1","clarification":null}',
        '{"answer":"已记录。","status":" Answered ","citations":["E1"]}',
        '{"answer":"已记录。","sources":"E1、[E1]"}',
        '{"answer":"已记录。 [E1]"}',
        '{"answer":"已记录。 【E1】"}',
        '{"status":"answered"}\n{"content":"已记录。","citations":["【E1】"]}',
        '```json\n{"status":"answered","answer":"已记录。","sources":["E1"]}\n```',
        '```\r\n{"status":"answered","sources":["E1"]}\r\n```\r\n已记录。',
    ],
)
def test_compact_shorthand_or_fenced_json(
    boundary: DeliveryBoundary, output: str
) -> None:
    boundary.text = output
    done = asyncio.run(collect(boundary))
    assert done["status"] == "answered"
    assert done["answer"] == "已记录。 [E1]"
    assert done["citation_ids"] == ["E1"]


def test_repeated_short_answer_never_exposes_conflicting_candidates(
    boundary: DeliveryBoundary,
) -> None:
    boundary.text = (
        '{"status":"answered"}\n'
        '{"status":"answered","answer":"见记录 [E1]。",'
        '"clarification":{"attribute":"格式","options":["甲","乙"]}}'
    )
    with pytest.raises(service.AnswerProtocolError):
        asyncio.run(collect(boundary))
    assert not any(event.event in {"delta", "done"} for event in boundary.events)


def test_markdown_renders_only_explicit_calculations_across_chunks(
    boundary: DeliveryBoundary,
) -> None:
    boundary.text = (
        '{"status":"answered"}\n'
        "打包 {{=floor(47/9)}} 组，余 **{{=47%9}}**。模板 {{name}} [E1]。{"
    )
    done = asyncio.run(collect(boundary))
    assert done["answer"] == "打包 5 组，余 **2**。模板 {{name}} [E1]。{"
    assert (
        "".join(str(e.data["text"]) for e in boundary.events if e.event == "delta")
        == done["answer"]
    )


def test_short_answer_keeps_literal_line_breaks(boundary: DeliveryBoundary) -> None:
    boundary.text = '{"answer":"材料已收到。\n下一步请登记。 [E1]","status":"answered"}'
    done = asyncio.run(collect(boundary))
    assert done["answer"] == "材料已收到。\n下一步请登记。 [E1]"
    assert done["citation_ids"] == ["E1"]


def test_status_followed_by_short_answer_merges_selected_sources(
    boundary: DeliveryBoundary,
) -> None:
    boundary.text = (
        '{"status":"answered","sources":["E1"]}\n\n'
        '{"answer":"已核算 {{=9+6}}。","status":"answered","sources":["E2"]}'
    )
    done = asyncio.run(collect(boundary))
    assert done["answer"] == "已核算 15。 [E1] [E2]"
    assert done["status"] == "citation_invalid"  # 第二份声明也要检查归属。


def test_markdown_can_also_use_selected_sources(boundary: DeliveryBoundary) -> None:
    boundary.text = '{"status":"answered","sources":["[E1]"]}\n保留原有格式。'
    done = asyncio.run(collect(boundary))
    assert done["status"] == "answered"
    assert done["answer"] == "保留原有格式。 [E1]"
    assert done["citation_ids"] == ["E1"]


def test_compact_answer_cannot_invent_sources(boundary: DeliveryBoundary) -> None:
    boundary.text = json.dumps(
        {"answer": "参考资料 [E1]。", "sources": ["E1", "E7"], "status": "answered"}
    )
    done = asyncio.run(collect(boundary))
    assert done["status"] == "citation_invalid"
    assert done["answer"] == "参考资料 [E1]。 [E7]"
    assert done["citation_ids"] == ["E1"]


def test_empty_choice_placeholder_preserves_citation_checks(
    boundary: DeliveryBoundary,
) -> None:
    boundary.text = (
        '{"status":"answered","clarification":[]}\n部分为 {{=75%×12}} [E8]。'
    )
    done = asyncio.run(collect(boundary))
    assert done["status"] == "citation_invalid"
    assert done["answer"] == "部分为 9 [E8]。"
    assert "target_context" not in done
    assert boundary.calls == 1


def test_alternate_source_list_keeps_unknown_ids_visible(
    boundary: DeliveryBoundary,
) -> None:
    boundary.text = '{"answer":"参考资料。","citations":"E1, E9"}'
    done = asyncio.run(collect(boundary))
    assert done["status"] == "citation_invalid"
    assert done["answer"] == "参考资料。 [E1] [E9]"


def test_single_candidate_keeps_confirmation_without_numbered_state(
    boundary: DeliveryBoundary,
) -> None:
    question = "你指的是归档服务吗？"
    boundary.evidence = "归档服务仅在运行窗口内执行。"
    boundary.text = output(["归档服务"], question)
    done = asyncio.run(collect(boundary))
    assert done["answer"] == question
    assert "target_context" not in done


def test_stream_preserves_markdown_and_does_not_count_body_in_header_limit() -> None:
    body = "    example = {}\n" + "正文" * 1200
    text = '{"status":"answered"}\n' + body
    for chunks in ([text], list(text)):
        parser = service.AnswerParser()
        assert "".join(parser.feed(part) for part in chunks) == body
        parser.finish()


def test_numbered_notice_only_returns_references_visible_in_final_answer(
    boundary: DeliveryBoundary,
) -> None:
    boundary.evidence = "蓝组与绿组分别维护不同的任务。"
    boundary.text = output(["蓝组", "绿组"], "请选择维护组 [E1]。")
    done = asyncio.run(collect(boundary))
    assert "1. 蓝组" in str(done["answer"])
    assert done["citation_ids"] == []


@pytest.mark.parametrize(
    "choices",
    [
        ["Atlas API", "Boreal API"],
        ["Atlas API", "Boreal API", "Cedar API"],
        ["Atlas API", "Boreal API", "Cedar API", "Dune API"],
    ],
)
def test_valid_choices_remain_selectable_without_recovery(
    boundary: DeliveryBoundary, choices: list[str]
) -> None:
    boundary.evidence = "、".join(choices) + "的开关说明。"
    boundary.text = output(choices, "请确认对象。")
    done = asyncio.run(collect(boundary))
    context = done["target_context"]
    assert isinstance(context, dict)
    assert context["options"] == choices
    for index, choice in enumerate(choices, 1):
        assert f"{index}. {choice}" in str(done["answer"])
    assert "clarification_recovery" not in done
    for incomplete in ([], ["Atlas API"]):
        with pytest.raises(ValueError):
            Clarification(attribute="开关", options=incomplete)


@pytest.mark.parametrize("ending", ["", "\n", "\n \t\n"])
@pytest.mark.parametrize("count", [2, 3, 4])
def test_complete_choices_without_body_deliver_after_normal_stream_end(
    boundary: DeliveryBoundary,
    caplog: pytest.LogCaptureFixture,
    ending: str,
    count: int,
) -> None:
    caplog.set_level("INFO", logger="zhiju.chat")
    choices = ["Atlas API", "Boreal API", "Cedar API", "Dune API"][:count]
    boundary.evidence = "、".join(choices) + "的开关说明。"
    boundary.text = output(choices).split("\n", 1)[0] + ending
    done = asyncio.run(collect(boundary))
    assert done["status"] == "needs_clarification"
    assert done["clarification_recovery"] == "metadata_only"
    assert done["citation_ids"] == []
    context = done["target_context"]
    assert isinstance(context, dict)
    assert context["options"] == choices
    assert context["question"] == "那它现在默认启用吗？"
    for index, choice in enumerate(choices, 1):
        assert f"{index}. {choice}" in str(done["answer"])
    assert not any(event.event == "delta" for event in boundary.events)
    assert done["usage"] == {
        "input_tokens": 980,
        "output_tokens": 88,
        "total_tokens": 1068,
    }
    assert boundary.calls == 1 and boundary.closed and boundary.tail_usage_read
    logs = [json.loads(r.message) for r in caplog.records if r.message.startswith("{")]
    assert any(r.get("clarification_recovery") == "metadata_only" for r in logs)


@pytest.mark.parametrize("ending", ["", "\n"])
def test_metadata_only_still_requires_current_candidate_sources(
    boundary: DeliveryBoundary, ending: str
) -> None:
    boundary.text = (
        output(["合成技术规范", "旧范围隐私对象"]).split("\n", 1)[0] + ending
    )
    with pytest.raises(service.AnswerProtocolError, match="来源"):
        asyncio.run(collect(boundary))
    assert not any(event.event in {"delta", "done"} for event in boundary.events)


@pytest.mark.parametrize(
    "header",
    [
        '{"status":"answered"}',
        '{"status":"needs_clarification"}',
        '{"status":"insufficient_evidence"}',
        '{"status":"conflicting_evidence"}',
        output([]).split("\n", 1)[0],
        output(["合成技术规范"]).split("\n", 1)[0],
        output(["Atlas API", "Boreal API"]).split("\n", 1)[0][:-1],
        output(["Atlas API", "Boreal API"]).split("\n", 1)[0] + " trailing",
    ],
)
def test_header_only_without_complete_choices_remains_error(
    boundary: DeliveryBoundary, header: str
) -> None:
    boundary.text = header
    with pytest.raises(service.AnswerProtocolError):
        asyncio.run(collect(boundary))
    assert not any(event.event in {"delta", "done"} for event in boundary.events)


@pytest.mark.parametrize("failure", ["missing-stop", "length", "network", "http"])
def test_metadata_only_never_recovers_interrupted_or_failed_stream(
    boundary: DeliveryBoundary, failure: str
) -> None:
    boundary.evidence = "Atlas API、Boreal API的开关说明。"
    boundary.text = output(["Atlas API", "Boreal API"]).split("\n", 1)[0]
    if failure == "missing-stop":
        boundary.finish = None
    elif failure == "length":
        boundary.finish = "length"
    elif failure == "network":
        boundary.network_failure = True
    else:
        boundary.http_status = 429
    with pytest.raises(ChatModelError):
        asyncio.run(collect(boundary))
    assert boundary.calls == 1
    assert not any(event.event in {"delta", "done"} for event in boundary.events)


def test_metadata_only_rechecks_access_after_receiving_all_model_output(
    boundary: DeliveryBoundary, monkeypatch: pytest.MonkeyPatch
) -> None:
    boundary.evidence = "Atlas API、Boreal API的开关说明。"
    boundary.text = output(["Atlas API", "Boreal API"]).split("\n", 1)[0]

    def validate_access(*args: object) -> None:
        if boundary.tail_usage_read:
            raise UnauthenticatedError("会话已失效")

    monkeypatch.setattr(service, "validate_access", validate_access)
    with pytest.raises(UnauthenticatedError):
        asyncio.run(collect(boundary))
    assert boundary.tail_usage_read and boundary.closed
    assert not any(event.event in {"delta", "done"} for event in boundary.events)
