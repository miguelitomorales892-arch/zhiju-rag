from pathlib import Path

import httpx
import pytest
from evaluation.product_capture import capture


def test_capture_checks_frozen_input_before_api(tmp_path: Path) -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        pytest.fail("invalid input must never reach the API")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(FileNotFoundError):
            capture(
                client, {}, tmp_path / "bundle.json", tmp_path / "output", lambda: None
            )


def test_capture_keeps_variants_and_stops_after_first_answer_failure(
    tmp_path: Path,
) -> None:
    import hashlib
    import json

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    content = b"evidence excerpt"
    (corpus / "d.md").write_bytes(content)
    turn = {
        "question": "Question to send",
        "reference": "Private reference",
        "qrels": {"d": 1},
        "evidence": [{"document": "d", "quote": content.decode()}],
    }
    bundle = tmp_path / "bundle.json"
    bundle.write_text(
        json.dumps(
            {
                "id": "fixture",
                "purpose": "development",
                "documents": [
                    {
                        "id": "d",
                        "path": "corpus/d.md",
                        "group": "test",
                        "sha256": hashlib.sha256(content).hexdigest(),
                        "product_version": "v1",
                    }
                ],
                "cases": [
                    {
                        "id": "case",
                        "group": "test",
                        "stratum": "business",
                        "label_source": "ai_assisted",
                        "turns": [turn, turn],
                    }
                ],
            }
        )
    )
    paths = []
    phases: list[str] = []
    dispatches: list[tuple[str, str]] = []

    def dispatch(kind: str, resource_id: str) -> None:
        dispatches.append((kind, resource_id))

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        paths.append(path)
        assert b"Private reference" not in request.content
        if path == "/retrieval/debug":
            body = json.loads(request.content)
            return httpx.Response(
                200, json={"results": [{"generation_id": body["options"]["mode"]}]}
            )
        if path == "/chat/stream":
            body = json.loads(request.content)
            assert body["conversation_id"] == "session"
            assert body["deep_search"] is False
            return httpx.Response(503)
        if path == "/uploads/u/index":
            assert json.loads(request.content) == {"product_version": "v1"}
        payload = {
            "/memories/settings": {"auto_enabled": False},
            "/knowledge-bases": {"id": "kb"},
            "/knowledge-bases/kb/uploads": [{"error": None, "upload": {"id": "u"}}],
            "/uploads/u/review": {},
            "/uploads/u": {"status": "parsed"},
            "/uploads/u/index": {"id": "g"},
            "/index-generations/g": {"status": "published", "chunk_count": 1},
            "/conversations": {"id": "session"},
        }[path]
        return httpx.Response(200, json=payload)

    out = tmp_path / "out"
    with httpx.Client(
        base_url="http://test", transport=httpx.MockTransport(handle)
    ) as client:
        with pytest.raises(RuntimeError, match="回答采集失败"):
            capture(
                client,
                {},
                bundle,
                out,
                lambda: None,
                begin_phase=phases.append,
                dispatch=dispatch,
            )
        with pytest.raises(FileExistsError):
            capture(client, {}, bundle, out, lambda: None)
    assert paths[-2:] == ["/conversations", "/chat/stream"]
    assert phases == ["ingestion", "retrieval", "answer"]
    assert dispatches == [("document", "u"), ("index", "g")]
    assert json.loads((out / "bindings.json").read_text()) == {"g": "d"}
    (row,) = json.loads((out / "records.json").read_text())
    assert row["retrieval_variants"]["vector"]["results"] == [
        {"generation_id": "vector"}
    ]
    assert row["retrieval"]["results"] == [{"generation_id": "hybrid"}]
    assert row["raw"]["http_status"] == 503
