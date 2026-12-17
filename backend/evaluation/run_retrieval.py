"""同一语料上的三模式开发对照；保留失败、原始排名和分类指标。"""

import argparse
import getpass
import hashlib
import json
import statistics
import time
from pathlib import Path

import httpx
from pydantic import BaseModel, Field


class RetrievalCase(BaseModel):
    id: str
    query: str
    expected_filename: str | None
    category: str
    options: dict[str, object] = Field(default_factory=dict)
    expected_context_terms: list[str] = Field(default_factory=list)


def run_cases(
    client: httpx.Client,
    token: str,
    knowledge_base_id: str,
    fixture: Path,
    output: Path,
    metadata: dict[str, object],
    variants: dict[str, dict[str, object]] | None = None,
) -> None:
    """顺序交错运行三模式，不把一次开发集成绩当泛化或回答正确率。"""
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    cases = [RetrievalCase.model_validate(case) for case in payload["cases"]]
    rows: list[dict[str, object]] = []
    measured: dict[str, list[tuple[str, bool, float, int]]] = {
        mode: [] for mode in (variants or {"vector": {}, "keyword": {}, "hybrid": {}})
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    for case in cases:
        for mode in measured:
            started = time.monotonic()
            response = client.post(
                "/retrieval/debug",
                headers={"Authorization": "Bearer " + token},
                json={
                    "query": case.query,
                    "knowledge_base_ids": [knowledge_base_id],
                    "top_k": 5,
                    "options": case.options
                    | (variants[mode] if variants else {"mode": mode}),
                },
            )
            elapsed = round((time.monotonic() - started) * 1000)
            result = response.json() if response.status_code == 200 else None
            names = [item["filename"] for item in result["results"]] if result else []
            rank = (
                names.index(case.expected_filename) + 1
                if case.expected_filename in names
                else None
            )
            success = response.status_code == 200 and (
                rank is not None if case.expected_filename else not names
            )
            rr = 1 / rank if rank else 0.0
            measured[mode].append((case.category, success, rr, elapsed))
            rows.append(
                {
                    "case": case.model_dump(),
                    "mode": mode,
                    "http_status": response.status_code,
                    "result": result,
                    "hit_at_5_or_expected_empty": success,
                    "reciprocal_rank_at_5": rr if case.expected_filename else None,
                    "elapsed_ms": elapsed,
                    "context_terms_match": all(
                        term
                        in "\n".join(
                            item["text"] for item in result.get("context_preview", [])
                        )
                        for term in case.expected_context_terms
                    )
                    if result and case.expected_context_terms
                    else None,
                }
            )
            summary: dict[str, object] = {}
            for name, values in measured.items():
                answerable = [v for v in values if v[0] != "empty_filter"]
                summary[name] = {
                    "cases": len(values),
                    "successes": sum(v[1] for v in values),
                    "document_hit_at_5": sum(v[1] for v in answerable) / len(answerable)
                    if answerable
                    else None,
                    "mrr_at_5": statistics.mean(v[2] for v in answerable)
                    if answerable
                    else None,
                    "median_elapsed_ms": statistics.median(v[3] for v in values)
                    if values
                    else None,
                    "categories": {
                        category: {
                            "cases": sum(v[0] == category for v in values),
                            "successes": sum(v[0] == category and v[1] for v in values),
                        }
                        for category in sorted({v[0] for v in values})
                    },
                    "rerank_fallbacks": sum(
                        row["mode"] == name
                        and isinstance(row["result"], dict)
                        and str(row["result"].get("rerank_status", "")).startswith(
                            "fallback_"
                        )
                        for row in rows
                    ),
                    "context_cases": sum(
                        row["mode"] == name and row["context_terms_match"] is not None
                        for row in rows
                    ),
                    "context_successes": sum(
                        row["mode"] == name and row["context_terms_match"] is True
                        for row in rows
                    ),
                }
            output.write_text(
                json.dumps(
                    {
                        "description": payload["description"],
                        "metadata": metadata,
                        "fixture_sha256": hashlib.sha256(
                            fixture.read_bytes()
                        ).hexdigest(),
                        "summary": summary,
                        "results": rows,
                        "cost": "unknown; query embedding usage not provided",
                        "human_quality": "not_scored",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        print(f"{case.id}: compared {'/'.join(measured)}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="固定公开语料上的三模式检索对照")
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--knowledge-base-id", required=True)
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "tests/fixtures/hybrid_cases.json",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--comparison", choices=("modes", "rerank"), default="modes")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("评测结果必须保存到仓库外")
    with httpx.Client(
        base_url=args.api_url, trust_env=False, timeout=180, follow_redirects=False
    ) as client:
        response = client.post(
            "/auth/login",
            json={
                "username": args.username,
                "password": getpass.getpass("测试账号密码："),
            },
        )
        if response.status_code != 200:
            raise SystemExit("测试账号登录失败")
        token = response.json()["access_token"]
        try:
            run_cases(
                client,
                token,
                args.knowledge_base_id,
                args.fixture,
                args.output,
                {"configuration": "caller_supplied"},
                variants={
                    "hybrid": {
                        "mode": "hybrid",
                        "rerank": False,
                        "expand_context": False,
                    },
                    "rerank": {
                        "mode": "hybrid",
                        "rerank": True,
                        "expand_context": False,
                    },
                    "expanded": {
                        "mode": "hybrid",
                        "rerank": True,
                        "expand_context": True,
                    },
                }
                if args.comparison == "rerank"
                else None,
            )
        finally:
            client.post("/auth/logout", headers={"Authorization": "Bearer " + token})


if __name__ == "__main__":
    main()
