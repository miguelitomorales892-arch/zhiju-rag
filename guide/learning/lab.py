"""星桥离线串讲。复用业务代码，以已记录的候选顺序和虚构的模型分包代替外部服务。"""

import argparse
import json
from pathlib import Path
from uuid import UUID, uuid4, uuid5

from zhiju.api.schemas.chat import ChatRequestBody
from zhiju.chat.citations import validate_citations
from zhiju.chat.context import order_context_candidates, prepare_context
from zhiju.chat.followups import resolve_question
from zhiju.chat.service import AnswerParser
from zhiju.file_rag.splitting import TextChunk, split_text
from zhiju.knowledge_base.retrieval_types import SearchHit, SearchResult
from zhiju.settings import Settings

MANUAL = Path(__file__).resolve().parents[2] / "app/docs/examples/星桥网关运维手册.md"


def replay_hits(chunks: list[TextChunk], kb: UUID) -> list[SearchHit]:
    """按本机示例中的起始行回放排名，分数仅用作占位符。"""
    document, generation, upload = uuid4(), uuid4(), uuid4()
    by_line = {c.start_line: (i, c) for i, c in enumerate(chunks)}
    if set(by_line) != {1, 5, 8, 11}:
        raise ValueError("手册或切分方式有变化，请先核对第 14 章示例")
    hits = []
    for rank, line in enumerate((8, 11, 1, 5), 1):
        index, c = by_line[line]
        hits.append(
            SearchHit(
                chunk_id=uuid5(generation, str(index)),
                document_id=document,
                generation_id=generation,
                upload_id=upload,
                knowledge_base_id=kb,
                filename=MANUAL.name,
                text=c.text,
                start_offset=c.start_offset,
                end_offset=c.end_offset,
                start_line=c.start_line,
                end_line=c.end_line,
                title_path=list(c.title_path),
                score=0.0,
                score_kind="bm25",
                product_version="v2.0",
                document_type="markdown",
                keyword_rank=rank,
                retrieval_rank=rank,
            )
        )
    return hits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--case", choices=("ok", "bad-id", "wrong-fact", "empty"), default="ok"
    )
    case = parser.parse_args().case
    kb = uuid4()
    body = ChatRequestBody(question="那遇到 HTTP 503 呢？", knowledge_base_ids=[kb])
    chunks = split_text(MANUAL.read_text(encoding="utf-8"), markdown=True)
    print("1 原文行段", [(c.start_line, c.end_line) for c in chunks])
    previous = "星桥网关返回 HTTP 401，能自动重试吗？"
    resolved = resolve_question(body.question, [previous], False, history_is_chain=True)
    print("2 检索问句", resolved.query)
    hits = [] if case == "empty" else replay_hits(chunks, kb)
    result = order_context_candidates(
        SearchResult(hits, "keyword", "lab", {}), resolved.query
    )
    if not result.results:
        print("3 无候选。实验在此停下。真实追问还可能进行受限澄清。")
        return
    prepared = prepare_context(
        result.results,
        body.question,
        Settings.model_construct(),
        user_context={
            "reference_context": {
                "status": resolved.reference_status,
                "user_questions": list(resolved.reference_history),
                "retrieval_query": resolved.query,
            }
        },
        table_query=resolved.query,
    )
    print("3 证据", [(c.id, c.start_line, c.end_line) for c in prepared.citations])
    data = json.loads(str(prepared.messages[-1].content))
    print("4 实际消息的第一条证据", data["evidence"][0])
    answer_parser = AnswerParser()
    label = "E9" if case == "bad-id" else "E1"
    times = 4 if case == "wrong-fact" else 3
    parts = [
        '{"sta',
        'tus":"answered"}',
        f"\n最多重试 {times} 次，",
        f"每次等 5 秒。[{label}]",
    ]
    answer = ""
    for part in parts:
        visible = answer_parser.feed(part)
        print("5 模拟分包", repr(part), "→", repr(visible))
        answer += visible
    checked = validate_citations(answer, prepared.citations)
    print("6 编号检查", checked)
    print("7 请对照原文判断", answer)


if __name__ == "__main__":
    main()
