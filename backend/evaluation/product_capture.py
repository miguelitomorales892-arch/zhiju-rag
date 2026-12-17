"""使用隔离产品 API 采集冻结题集的原始结果。"""

import hashlib
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from evaluation.product_benchmark import load_bundle, question_request
from evaluation.run_acceptance import VARIANTS, answer_once


def capture(
    client: httpx.Client,
    headers: dict[str, str],
    bundle_path: Path,
    output: Path,
    check_guard: Callable[[], None],
    *,
    begin_phase: Callable[[str], None] | None = None,
    metadata: dict[str, Any] | None = None,
    dispatch: Callable[[str, str], None] | None = None,
    member_headers: dict[str, str] | None = None,
) -> None:
    """串行执行；完成或失败时均输出已取得的记录。"""
    bundle_hash = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    bundle = load_bundle(bundle_path)
    if hashlib.sha256(bundle_path.read_bytes()).hexdigest() != bundle_hash:
        raise ValueError("题集在校验时发生变化")
    documents = {}
    for doc in bundle.documents:
        content = (bundle_path.parent / doc.path).read_bytes()
        if hashlib.sha256(content).hexdigest() != doc.sha256:
            raise ValueError("入库原文在校验后发生变化")
        documents[doc.id] = content
    output.mkdir(exist_ok=False)
    records: list[dict[str, Any]] = []
    bindings: dict[str, str] = {}
    libraries: dict[str, str] = {}
    actor = member_headers if member_headers is not None else headers
    current: dict[str, Any] = {}

    def journal(event: str, data: dict[str, Any]) -> None:
        with (output / "api-events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps({"event": event, **data}, ensure_ascii=False) + "\n"
            )

    def save(name: str, data: object) -> None:
        with (output / name).open("x", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)

    def api(method: str, path: str, auth: dict[str, str], **kwargs: Any) -> Any:
        check_guard()
        response = client.request(method, path, headers=auth, **kwargs)
        response.raise_for_status()
        return response.json() if response.content else None

    def wait(path: str, target: str) -> dict[str, Any]:
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            state: dict[str, Any] = api("GET", path, headers)
            if state["status"] == target:
                return state
            if state["status"] in {"failed", "cancelled"}:
                raise RuntimeError("文档处理失败")
            time.sleep(0.5)
        raise TimeoutError("文档处理超时")

    save(
        "environment.json",
        {
            "bundle_sha256": bundle_hash,
            "documents": {doc.id: doc.sha256 for doc in bundle.documents},
            "metadata": metadata or {},
            "retrieval_variants": {key: VARIANTS[key] for key in ("vector", "rerank")},
        },
    )
    try:
        if begin_phase:
            begin_phase("ingestion")
        memory = api("PATCH", "/memories/settings", actor, json={"auto_enabled": False})
        if memory["auto_enabled"] is not False:
            raise RuntimeError("自动记忆未关闭")
        with (output / "ingestion.jsonl").open("x", encoding="utf-8") as ingestion:
            for doc in bundle.documents:
                current = {"document_id": doc.id, "group": doc.group}
                if doc.group not in libraries:
                    libraries[doc.group] = api(
                        "POST",
                        "/knowledge-bases",
                        headers,
                        json={"name": "S15-" + doc.group},
                    )["id"]
                kb = libraries[doc.group]
                uploaded = api(
                    "POST",
                    f"/knowledge-bases/{kb}/uploads",
                    headers,
                    files={
                        "files": (doc.id + ".md", documents[doc.id], "text/markdown")
                    },
                )
                if len(uploaded) != 1 or uploaded[0]["error"] is not None:
                    raise RuntimeError("文档上传失败")
                upload = uploaded[0]["upload"]["id"]
                current["upload_id"] = upload
                api(
                    "POST",
                    f"/uploads/{upload}/review",
                    headers,
                    json={"decision": "approve"},
                )
                if dispatch:
                    dispatch("document", upload)
                wait(f"/uploads/{upload}", "parsed")
                options = (
                    {"product_version": doc.product_version}
                    if doc.product_version
                    else {}
                )
                generation = api(
                    "POST", f"/uploads/{upload}/index", headers, json=options
                )["id"]
                current["generation_id"] = generation
                if dispatch:
                    dispatch("index", generation)
                state = wait(f"/index-generations/{generation}", "published")
                bindings[generation] = doc.id
                ingestion.write(
                    json.dumps(
                        current | {"chunks": state["chunk_count"]}, ensure_ascii=False
                    )
                    + "\n"
                )
                ingestion.flush()
        if begin_phase:
            begin_phase("retrieval")
        first_turns = {}
        for case in bundle.cases:
            row: dict[str, Any] = {
                "case_id": case.id,
                "turn": 0,
                "raw": {"failure": "not_collected"},
            }
            first_turns[case.id] = row
            records.append(row)
            variants: dict[str, Any] = {}
            row["retrieval_variants"] = variants
            for variant in ("vector", "rerank"):
                current = {"case_id": case.id, "turn": 0, "variant": variant}
                search_options: dict[str, object] = dict(VARIANTS[variant])
                if case.turns[0].product_version:
                    search_options["product_version"] = case.turns[0].product_version
                request = {
                    "query": case.turns[0].question,
                    "top_k": 5,
                    "knowledge_base_ids": [libraries[case.group]],
                    "options": search_options,
                }
                result: dict[str, Any] = {"failure": "interrupted", "request": request}
                variants[variant] = result
                if variant == "rerank":
                    row["retrieval"] = result
                journal("retrieval_request", current | {"request": request})
                try:
                    result.update(
                        api("POST", "/retrieval/debug", headers, json=request)
                    )
                    if str(result.get("rerank_status", "")).startswith("fallback_"):
                        result["failure"] = result["rerank_status"]
                        raise RuntimeError("独立检索发生重排降级")
                    check_guard()
                    if not isinstance(result.get("results"), list):
                        raise ValueError("检索响应缺少结果")
                    result["failure"] = None
                except httpx.HTTPStatusError as error:
                    result.update(
                        failure="http_failure", http_status=error.response.status_code
                    )
                    raise
                except httpx.RequestError:
                    result["failure"] = "network_failure"
                    raise
                finally:
                    journal("retrieval_response", current | result)
        if begin_phase:
            begin_phase("answer")
        generations = {doc: generation for generation, doc in bindings.items()}
        for case in bundle.cases:
            current = {"case_id": case.id, "turn": 0}
            conversation = None
            if len(case.turns) > 1:
                conversation = api(
                    "POST", "/conversations", actor, json={"title": case.id}
                )["id"]
            for index in range(len(case.turns)):
                current = {"case_id": case.id, "turn": index}
                request = question_request(
                    case,
                    index,
                    libraries[case.group],
                    generations,
                    conversation_id=conversation,
                )
                row = (
                    first_turns[case.id]
                    if index == 0
                    else {
                        "case_id": case.id,
                        "turn": index,
                        "raw": {"failure": "not_collected"},
                    }
                )
                if index:
                    records.append(row)
                row["request"] = request
                check_guard()
                journal("answer_request", current | {"request": request})
                row["raw"] = answer_once(client, actor, request)
                if any(
                    str(event["data"].get("rerank_status", "")).startswith("fallback_")
                    for event in row["raw"]["events"]
                ):
                    row["raw"]["failure"] = row["raw"]["failure"] or "rerank_fallback"
                journal("answer_response", current | {"raw": row["raw"]})
                check_guard()
                if row["raw"]["failure"] is not None:
                    raise RuntimeError("回答采集失败")
    except BaseException as error:
        save("failure.json", current | {"error": type(error).__name__})
        raise
    finally:
        save("records.json", records)
        save("bindings.json", bindings)
        save("libraries.json", libraries)
