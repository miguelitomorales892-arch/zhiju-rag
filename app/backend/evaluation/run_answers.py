"""逐题保留回答与证据，不以引用ID合法率冒充语义正确率。

从 backend 执行 python -m evaluation.run_answers --help。
命令行交互读取密码；程序调用可传入已经认证的专用测试会话。
"""

import argparse
import getpass
import hashlib
import json
import time
from pathlib import Path

import httpx
from pydantic import BaseModel, Field


class AnswerCase(BaseModel):
    id: str
    category: str
    question: str
    expected_status: str
    expected_documents: list[str]
    answer_points: list[str]
    source_quotes: list[str]
    retrieval_case_index: int | None = None


class Source(BaseModel):
    id: str
    filename: str
    text: str
    document_id: str
    generation_id: str
    upload_id: str
    start_offset: int
    end_offset: int
    start_line: int
    end_line: int


class Answer(BaseModel):
    status: str
    answer: str
    citation_ids: list[str]
    usage: dict[str, int] | None = None
    timings: dict[str, int | None] = Field(default_factory=dict)


def run_cases(
    client: httpx.Client,
    token: str,
    knowledge_base_id: str,
    fixture: Path,
    output: Path,
    metadata: dict[str, object],
) -> None:
    """只保存指定评测样本；每题后落盘，故障不抹掉已有结果。"""
    payload = json.loads(fixture.read_text(encoding="utf-8"))
    cases = [AnswerCase.model_validate(item) for item in payload["cases"]]
    results: list[dict[str, object]] = []
    output.parent.mkdir(parents=True, exist_ok=True)
    for case in cases:
        started = time.monotonic()
        sources: list[Source] = []
        answer: Answer | None = None
        failure: str | None = None
        try:
            with client.stream(
                "POST",
                "/chat/stream",
                headers={"Authorization": "Bearer " + token},
                json={
                    "question": case.question,
                    "knowledge_base_ids": [knowledge_base_id],
                },
            ) as response:
                response.raise_for_status()
                event = ""
                for line in response.iter_lines():
                    if line.startswith("event: "):
                        event = line[7:]
                    elif line.startswith("data: "):
                        data = json.loads(line[6:])
                        if event == "evidence":
                            sources = [
                                Source.model_validate(item)
                                for item in data["citations"]
                            ]
                        elif event == "done":
                            answer = Answer.model_validate(data)
                        elif event == "error":
                            failure = str(data.get("code", "stream_error"))
            if answer is None and failure is None:
                failure = "missing_terminal_answer"
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            failure = type(exc).__name__
        ids = set(answer.citation_ids) if answer else set()
        evidence_ids = {item.id for item in sources}
        expected = {name + ".md" for name in case.expected_documents}
        retrieved = {item.filename for item in sources}
        results.append(
            {
                "case": case.model_dump(),
                "answer": answer.model_dump() if answer else None,
                "sources": [item.model_dump() for item in sources],
                "failure": failure,
                "elapsed_ms": round((time.monotonic() - started) * 1000),
                "all_expected_documents_retrieved": expected.issubset(retrieved)
                if expected
                else None,
                "citation_ids_valid": ids.issubset(evidence_ids) if answer else None,
                "expected_status_matches": answer.status == case.expected_status
                if answer
                else False,
                "human_review": "not_reviewed",
                "cost": "unknown",
            }
        )
        report = {
            "description": payload["description"],
            "metadata": metadata,
            "fixture_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest(),
            "results": results,
            "semantic_metrics": "not_human_scored",
        }
        output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"{case.id}: {answer.status if answer else failure}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="公开开发样本逐题评测；输出必须放仓库外"
    )
    parser.add_argument("--api-url", required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--knowledge-base-id", required=True)
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path(__file__).resolve().parents[1]
        / "tests/fixtures/answer_cases.json",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("运行结果必须保存到代码仓库外，例如 .local/verification")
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
            )
        finally:
            client.post("/auth/logout", headers={"Authorization": "Bearer " + token})


if __name__ == "__main__":
    main()
