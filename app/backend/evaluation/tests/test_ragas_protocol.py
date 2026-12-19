"""v2入口不得把拒答转成幻觉或绕过物理请求边界。"""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from evaluation.quality_protocol import ResponseAnnotation, case_fingerprint
from evaluation.ragas_protocol import score_response_faithfulness
from evaluation.tests.test_ragas_evaluation import config, reply, sample


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kind,status",
    [("pure_refusal", "not_applicable"), ("mixed", "unknown"), ("unknown", "unknown")],
)
async def test_non_answer_routes_without_outbound_calls(
    tmp_path: Path, kind: str, status: str
) -> None:
    case = sample()
    case["target"] = "Unable to answer based on given passages."
    annotation = ResponseAnnotation.model_validate(
        {
            "input_sha256": case_fingerprint(case),
            "response_kind": kind,
            "source": "ai_assisted",
            "reviewer": "offline",
            "reason": "按冻结内容复核",
        }
    )

    def forbidden(request: httpx.Request) -> httpx.Response:
        pytest.fail("不应发出模型请求")

    result = await score_response_faithfulness(
        case,
        annotation,
        config(),
        tmp_path / "case",
        transport=httpx.MockTransport(forbidden),
    )
    assert result["metric"]["status"] == status
    assert result["metric"]["value"] is None and result["requests"] == 0
    assert result["annotation"]["source"] == "ai_assisted"
    assert "supported" not in result
    with pytest.raises(FileExistsError):
        await score_response_faithfulness(
            case,
            annotation,
            config(),
            tmp_path / "case",
            transport=httpx.MockTransport(forbidden),
        )


@pytest.mark.asyncio
async def test_stale_annotation_is_rejected_before_any_artifact(tmp_path: Path) -> None:
    annotation = ResponseAnnotation(input_sha256="a" * 64)
    with pytest.raises(ValueError, match="哈希"):
        await score_response_faithfulness(
            sample(), annotation, config(), tmp_path / "case"
        )
    assert not (tmp_path / "case").exists()


@pytest.mark.asyncio
async def test_unreviewed_route_retains_source(tmp_path: Path) -> None:
    case = sample()
    annotation = ResponseAnnotation(input_sha256=case_fingerprint(case))
    result = await score_response_faithfulness(
        case, annotation, config(), tmp_path / "case"
    )
    assert result["metric"]["source"] == "unreviewed"
    assert result["requests"] == 0


@pytest.mark.asyncio
async def test_answer_without_context_is_saved_as_unknown(tmp_path: Path) -> None:
    case = sample()
    case["evidence"] = []
    annotation = ResponseAnnotation(
        input_sha256=case_fingerprint(case),
        response_kind="answer",
        source="ai_assisted",
        reviewer="offline",
        reason="有事实回答但检索为空",
    )
    result = await score_response_faithfulness(
        case, annotation, config(), tmp_path / "case"
    )
    assert result["metric"]["status"] == "unknown"
    assert result["requests"] == 0
    assert (tmp_path / "case" / "result.json").is_file()


@pytest.mark.asyncio
@pytest.mark.parametrize("http_failure", [False, True])
async def test_factual_route_preserves_official_score_and_failures(
    tmp_path: Path, http_failure: bool
) -> None:
    case = sample()
    annotation = ResponseAnnotation(
        input_sha256=case_fingerprint(case),
        response_kind="answer",
        source="human_reviewed",
        reviewer="fixture-author",
        reason="公开虚构断言",
    )
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        assert "fixture-author" not in request.content.decode()
        assert "SECRET_GOLD" not in request.content.decode()
        if http_failure:
            return httpx.Response(503, json={"error": "unavailable"})
        if len(bodies) == 1:
            return reply({"statements": ["A opened.", "B closed."]})
        return reply(
            {
                "statements": [
                    {"statement": "A opened.", "reason": "explicit", "verdict": 1},
                    {"statement": "B closed.", "reason": "absent", "verdict": 0},
                ]
            }
        )

    result = await score_response_faithfulness(
        case,
        annotation,
        config(),
        tmp_path / "case",
        transport=httpx.MockTransport(handler),
    )
    assert result["requests"] == len(bodies) == (1 if http_failure else 2)
    assert result["metric"]["status"] == ("unknown" if http_failure else "measured")
    assert result["metric"]["value"] == (None if http_failure else 0.5)
    assert result["metric"]["source"] == "ai_assisted"
    assert result["fatal"] is http_failure
    assert (tmp_path / "case" / "official" / "result.json").is_file()
