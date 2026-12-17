import asyncio
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

import httpx
import pytest
from evaluation.product_benchmark import load_bundle, prepare_records
from evaluation.product_scoring import score_batch
from evaluation.ragas_product import EmbeddingConfig
from evaluation.tests.test_product_benchmark import bundle_file, result
from evaluation.tests.test_ragas_evaluation import config, reply
from evaluation.tests.test_ragas_product import annotation


@pytest.mark.asyncio
async def test_dry_run_retains_full_denominator(tmp_path: Path) -> None:
    bundle_path = bundle_file(tmp_path)
    prepared = prepare_records(load_bundle(bundle_path), [], {})
    report = await score_batch(bundle_path, prepared, {}, tmp_path / "out")
    assert report["run_kind"] == "dry_run"
    assert report["budget"]["used"] == {"chat": 0, "embedding": 0}
    assert len(report["rows"]) == len(prepared)
    assert (tmp_path / "out" / "report" / "report.html").is_file()


@pytest.mark.asyncio
async def test_incomplete_batch_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="冻结"):
        await score_batch(bundle_file(tmp_path), [], {}, tmp_path / "out")
    assert not (tmp_path / "out").exists()


def _authorization(
    bundle: Path,
    prepared: list[dict[str, Any]],
    *,
    verified: bool = True,
    stopped: str = "capture_complete",
) -> Path:
    path = bundle.with_name("authorization.json")
    verification = bundle.with_name("step4.json")
    verification.write_text(
        json.dumps(
            {
                "canonical_bundle_path": str(bundle.resolve()),
                "source_sha256": {
                    str(bundle): hashlib.sha256(bundle.read_bytes()).hexdigest()
                },
            }
        ),
        encoding="utf-8",
    )
    capture_report = bundle.with_name("capture-report.json")
    frozen = load_bundle(bundle)
    capture_report.write_text(
        json.dumps(
            {
                "records_sha256": "b" * 64,
                "status": "capture_complete",
                "cases": len(frozen.cases),
                "turns": sum(len(case.turns) for case in frozen.cases),
                "documents": len(frozen.documents),
                "product_counts": {"stopped": stopped},
            }
        ),
        encoding="utf-8",
    )
    prepared_artifact = bundle.with_name("prepared.json")
    prepared_artifact.write_text(
        json.dumps(
            {
                "bundle_sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
                "records_sha256": "b" * 64,
                "rows": prepared,
            }
        ),
        encoding="utf-8",
    )
    path.write_text(
        json.dumps(
            {
                "step4_verified": verified,
                "scoring_config": {
                    "chat": {
                        "model": config().model,
                        "base_url": config().base_url,
                        "max_output_tokens": config().max_output_tokens,
                    },
                    "embedding": {
                        "model": "embed-test",
                        "base_url": "https://example.invalid/v1",
                    },
                },
                "prepared_path": str(prepared_artifact),
                "prepared_sha256": hashlib.sha256(
                    prepared_artifact.read_bytes()
                ).hexdigest(),
                "capture_report_path": str(capture_report),
                "capture_report_sha256": hashlib.sha256(
                    capture_report.read_bytes()
                ).hexdigest(),
                "step4_verification_path": str(verification),
                "step4_verification_sha256": hashlib.sha256(
                    verification.read_bytes()
                ).hexdigest(),
                "condition": "step4_complete_and_verified",
                "bundle_sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(),
                "maximum_physical_requests": 799,
                "component_caps": {
                    "judge_chat": 272,
                    "judge_embedding": 80,
                    "product": 447,
                },
            }
        ),
        encoding="utf-8",
    )
    return path


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "route",
    [
        "success",
        "http",
        "cancel",
        "refusal",
        "unreviewed",
        "no_gold",
        "closed",
        "stale",
        "foreign_prepared",
        "copied_authorization",
        "copied_bundle",
        "partial_capture",
        "foreign_config",
    ],
)
async def test_official_batch_routes(tmp_path: Path, route: str) -> None:
    bundle = bundle_file(tmp_path)
    if route == "no_gold":
        content = json.loads(bundle.read_text(encoding="utf-8"))
        content["cases"][0]["turns"][0]["reference_format"] = "short_answer"
        bundle.write_text(json.dumps(content), encoding="utf-8")
    prepared = prepare_records(
        load_bundle(bundle), [{"case_id": "c", "turn": 0, "raw": result()}], {"g": "a"}
    )
    reviewed = annotation(
        prepared[0]["inputs"], "pure_refusal" if route == "refusal" else "answer"
    ).model_dump()
    if route == "stale":
        reviewed["input_sha256"] = "a" * 64
    annotations = {} if route == "unreviewed" else {"c:0": reviewed}
    chat_calls = 0
    embedding_calls = 0
    verdict = {
        "statements": [{"statement": "A opened.", "reason": "yes", "verdict": 1}]
    }
    replies = [
        {"statements": ["A opened."]},
        verdict,
        *[{"question": "When did A open?", "noncommittal": 0}] * 3,
        {"claims": ["A opened."]},
        verdict,
        {"claims": ["A opened."]},
        verdict,
    ]

    def chat_handler(request: httpx.Request) -> httpx.Response:
        nonlocal chat_calls
        chat_calls += 1
        if route == "http":
            return httpx.Response(429, json={"error": "test"})
        if route == "cancel":
            raise asyncio.CancelledError
        if chat_calls <= 5:
            assert "SECRET_GOLD" not in request.content.decode()
        return reply(replies[chat_calls - 1])

    def embedding_handler(request: httpx.Request) -> httpx.Response:
        nonlocal embedding_calls
        embedding_calls += 1
        inputs = json.loads(request.content)["input"]
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "embed-test",
                "data": [
                    {"object": "embedding", "index": i, "embedding": [1.0, 0.0]}
                    for i in range(len(inputs) if isinstance(inputs, list) else 1)
                ],
                "usage": {"prompt_tokens": 4, "total_tokens": 4},
            },
        )

    output = tmp_path / "out"
    auth = _authorization(
        bundle,
        prepared,
        verified=route != "closed",
        stopped="capture_failure" if route == "partial_capture" else "capture_complete",
    )
    if route == "foreign_prepared":
        prepared[0]["inputs"]["target"] += " fabricated"
        annotations["c:0"] = annotation(prepared[0]["inputs"]).model_dump()
    if route == "copied_authorization":
        copied = tmp_path / "copy.json"
        copied.write_bytes(auth.read_bytes())
        auth = copied
    if route == "copied_bundle":
        copied_dir = tmp_path / "copy"
        shutil.copytree(tmp_path, copied_dir, ignore=shutil.ignore_patterns("copy"))
        bundle = copied_dir / bundle.name
        auth = copied_dir / auth.name
    call = score_batch(
        bundle,
        prepared,
        annotations,
        output,
        authorization_path=auth,
        chat=config(),
        embedding=EmbeddingConfig(
            "foreign" if route == "foreign_config" else "embed-test",
            "https://example.invalid/v1",
            "embed-key",
        ),
        chat_transport_factory=lambda: httpx.MockTransport(chat_handler),
        embedding_transport_factory=lambda: httpx.MockTransport(embedding_handler),
    )
    if route in (
        "closed",
        "stale",
        "foreign_prepared",
        "copied_authorization",
        "copied_bundle",
        "partial_capture",
        "foreign_config",
    ):
        with pytest.raises(ValueError):
            await call
        assert not output.exists() and chat_calls == embedding_calls == 0
        return
    if route == "cancel":
        with pytest.raises(asyncio.CancelledError):
            await call
        report = json.loads((output / "report/report.json").read_text(encoding="utf-8"))
    else:
        report = await call
    assert report["budget"]["used"] == {
        "chat": chat_calls,
        "embedding": embedding_calls,
    }
    assert report["human_review"] == "pending"
    metrics = report["rows"][0]["metrics"]
    if route == "success":
        assert (chat_calls, embedding_calls) == (9, 2)
        assert all(
            metrics[key]["status"] == "measured"
            for key in ("faithfulness", "answer_relevancy", "factual_correctness")
        )
    elif route == "no_gold":
        assert (chat_calls, embedding_calls) == (5, 2)
        assert metrics["factual_correctness"]["status"] == "unknown"
    elif route in ("http", "cancel"):
        assert (chat_calls, embedding_calls) == (1, 0)
        assert report["budget"]["stopped"] == (
            "http_failure" if route == "http" else "cancelled"
        )
        assert metrics["answer_relevancy"]["status"] == "unknown"
    else:
        assert (chat_calls, embedding_calls) == (0, 0)
        assert metrics["faithfulness"]["status"] == (
            "not_applicable" if route == "refusal" else "unknown"
        )
    assert "test-secret" not in (output / "report/report.json").read_text(
        encoding="utf-8"
    )
