"""候选集逐题留痕；真实语义评分由独立人工记录补充。"""

import json
import time
from pathlib import Path
from typing import Any

import httpx

from evaluation.acceptance import latency_summary

VARIANTS: dict[str, dict[str, object]] = {
    "vector": {"mode": "vector", "rerank": False, "expand_context": False},
    "hybrid": {"mode": "hybrid", "rerank": False, "expand_context": False},
    "rerank": {"mode": "hybrid", "rerank": True, "expand_context": False},
    "expanded": {"mode": "hybrid", "rerank": True, "expand_context": True},
}


def score_sources(
    turn: dict[str, Any], sources: list[dict[str, Any]]
) -> tuple[float | None, bool | None]:
    """以文件名与冻结原文摘录对应来源；不会把同文档其他段视为证据。"""
    groups = turn["evidence_groups"]
    matched: list[str] = []
    for source in sources[:5]:
        # 单条来源可以同时覆盖多个必要事实；每组的替代项只需满足一项。
        for index, group in enumerate(groups):
            if any(
                source["filename"] == item["source_id"] + ".md"
                and item["quote"] in source["text"]
                for item in group
            ):
                matched.append(str(index))
    # 来源先截断再匹配；这里的组数不受top5字符串数量再次截断影响。
    if not groups:
        return None, None
    hits = len(set(matched))
    return hits / len(groups), hits == len(groups)


def answer_once(
    client: httpx.Client, headers: dict[str, str], body: dict[str, object]
) -> dict[str, Any]:
    """SSE的首个非空delta才是首答案token；失败与无token状态均保留。"""
    started = time.monotonic()
    first = None
    sources: list[dict[str, Any]] = []
    answer: dict[str, Any] | None = None
    failure = None
    status = None
    request_id = None
    events: list[dict[str, Any]] = []
    try:
        with client.stream(
            "POST", "/chat/stream", headers=headers, json=body
        ) as response:
            status = response.status_code
            request_id = response.headers.get("X-Request-ID")
            response.raise_for_status()
            event = ""
            for line in response.iter_lines():
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data = json.loads(line[6:])
                    if event == "delta" and data.get("text") and first is None:
                        first = (time.monotonic() - started) * 1000
                    elif event == "evidence":
                        sources = data["citations"]
                    elif event == "done":
                        answer = data
                    elif event == "error":
                        failure = str(data.get("code", "stream_error"))
                    if event != "delta":
                        events.append({"event": event, "data": data})
        if answer is None and failure is None:
            failure = "missing_terminal_answer"
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        failure = type(exc).__name__
    return {
        "http_status": status,
        "request_id": request_id,
        "answer": answer,
        "sources": sources,
        "events": events,
        "failure": failure,
        "elapsed_ms": (time.monotonic() - started) * 1000,
        "first_answer_token_ms": first,
        "cost": "unknown",
        "human_review": "pending",
    }


def run_suite(
    client: httpx.Client,
    headers: dict[str, str],
    libraries: dict[str, str],
    fixture: Path,
    output: Path,
) -> None:
    """200整题含多轮；每题只跑一次，另固定3题×两模式×三轮对照。"""
    cases: list[dict[str, Any]] = json.loads(fixture.read_text(encoding="utf-8"))[
        "cases"
    ]
    if len(cases) > 200 or sum(len(case["turns"]) for case in cases) > 230:
        raise ValueError("超过本批授权范围：200整题/230轮")
    output.mkdir(parents=True, exist_ok=True)
    if any(
        (output / name).exists()
        for name in ("answers.jsonl", "retrieval.jsonl", "repeats.jsonl")
    ):
        raise ValueError("拒绝覆盖已有原始结果；请使用新目录并明确重跑理由")
    configured = client.patch(
        "/memories/settings", headers=headers, json={"auto_enabled": False}
    )
    configured.raise_for_status()
    with (output / "retrieval.jsonl").open("w", encoding="utf-8") as stream:
        for case in cases:
            # 多轮检索的语境改写由真实会话回答路径检验；独立检索仅测首轮。
            turn = case["turns"][0]
            for variant, options in VARIANTS.items():
                started = time.monotonic()
                result = None
                failure = None
                try:
                    response = client.post(
                        "/retrieval/debug",
                        headers=headers,
                        json={
                            "query": turn["question"],
                            "knowledge_base_ids": [libraries[case["split"]]],
                            "top_k": 5,
                            "options": options,
                        },
                    )
                    response.raise_for_status()
                    result = response.json()
                except (httpx.HTTPError, ValueError) as exc:
                    failure = type(exc).__name__
                recall, complete = score_sources(
                    turn, result["results"] if result else []
                )
                stream.write(
                    json.dumps(
                        {
                            "id": case["id"],
                            "split": case["split"],
                            "category": case["category"],
                            "variant": variant,
                            "recall_at_5": recall,
                            "complete_hit": complete,
                            "elapsed_ms": (time.monotonic() - started) * 1000,
                            "failure": failure,
                            "result": result,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                stream.flush()
            print(f"Retrieval {case['id']}", flush=True)
    rows: list[dict[str, Any]] = []
    with (output / "answers.jsonl").open("w", encoding="utf-8") as stream:
        for case in cases:
            conversation = client.post(
                "/conversations", headers=headers, json={"title": case["id"]}
            )
            conversation.raise_for_status()
            turns = []
            for turn in case["turns"]:
                result = answer_once(
                    client,
                    headers,
                    {
                        "question": turn["question"],
                        "knowledge_base_ids": [libraries[case["split"]]],
                        "conversation_id": conversation.json()["id"],
                        "options": VARIANTS["vector"],
                    },
                )
                recall, complete = score_sources(turn, result["sources"])
                result.update(
                    {
                        "question": turn["question"],
                        "evidence_recall": recall,
                        "complete_hit": complete,
                    }
                )
                turns.append(result)
            row = {"case": case, "turns": turns, "review_status": "pending"}
            rows.append(row)
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            stream.flush()
            print(
                f"Answer {case['id']}: {[t['failure'] or t['answer']['status'] for t in turns]}",
                flush=True,
            )
    selected = [
        case
        for case in cases
        if case["split"] == "dev" and case["category"] == "cross_document"
    ][:3]
    with (output / "repeats.jsonl").open("w", encoding="utf-8") as stream:
        for repeat in range(3):
            for case in selected:
                for deep in (False, True):
                    result = answer_once(
                        client,
                        headers,
                        {
                            "question": case["turns"][0]["question"],
                            "knowledge_base_ids": [libraries["dev"]],
                            "options": VARIANTS["vector"],
                            "deep_search": deep,
                        },
                    )
                    stream.write(
                        json.dumps(
                            {
                                "id": case["id"],
                                "repeat": repeat,
                                "deep": deep,
                                **result,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                    stream.flush()
    all_turns = [turn for row in rows for turn in row["turns"]]
    latencies = latency_summary(
        [turn["elapsed_ms"] for turn in all_turns],
        failures=sum(turn["failure"] is not None for turn in all_turns),
        timeouts=sum("timeout" in str(turn["failure"]).lower() for turn in all_turns),
    )
    (output / "summary.json").write_text(
        json.dumps(
            {
                "cases": len(rows),
                "turns": len(all_turns),
                "latency": latencies,
                "semantic_metrics": "pending_human_review",
                "cost": "unknown",
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
