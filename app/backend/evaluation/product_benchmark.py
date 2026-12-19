"""产品开发题集校验与真实输出适配；默认只读本地文件，不调用模型。"""

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from evaluation.quality_protocol import ResponseAnnotation, case_fingerprint
from evaluation.ranking import rank_metrics


class FrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Document(FrozenModel):
    id: str = Field(min_length=1)
    path: str
    group: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_url: str | None = None
    license: str | None = None
    source_revision: str | None = None
    product_version: str | None = None


class Evidence(FrozenModel):
    document: str
    quote: str = Field(min_length=1)


class Turn(FrozenModel):
    question: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    reference_format: Literal["narrative", "short_answer"] = "narrative"
    expected: Literal["answered", "refused"] = "answered"
    qrels: dict[str, int]
    evidence: list[Evidence]
    task: Literal["qa", "compare", "summary"] = "qa"
    target_documents: list[str] = Field(default_factory=list)
    product_version: str | None = None


class BenchmarkCase(FrozenModel):
    id: str = Field(min_length=1)
    group: str
    stratum: Literal["chatchat", "public", "business"]
    label_source: Literal["official_dataset", "ai_assisted"]
    category: str = "qa"
    original_id: str | None = None
    human_review: Literal["pending"] = "pending"
    turns: list[Turn] = Field(min_length=1)


class Bundle(FrozenModel):
    id: str
    purpose: Literal["development"]
    provenance: dict[str, Any] = Field(default_factory=dict)
    documents: list[Document] = Field(min_length=1)
    cases: list[BenchmarkCase] = Field(min_length=1)


def load_bundle(path: Path) -> Bundle:
    """验证哈希、入库路径、题目范围和支持摘录；标签文件禁止作为入库文档。"""
    bundle = Bundle.model_validate_json(path.read_text(encoding="utf-8"))
    if len({d.id for d in bundle.documents}) != len(bundle.documents) or len(
        {c.id for c in bundle.cases}
    ) != len(bundle.cases):
        raise ValueError("题目或文档ID重复")
    corpus = (path.parent / "corpus").resolve()
    docs = {doc.id: doc for doc in bundle.documents}
    texts: dict[str, str] = {}
    for doc in bundle.documents:
        source = (path.parent / doc.path).resolve()
        if not source.is_relative_to(corpus) or not source.is_file():
            raise ValueError("文档路径必须为corpus内的现存文件")
        content = source.read_bytes()
        if hashlib.sha256(content).hexdigest() != doc.sha256:
            raise ValueError("原始文档哈希不匹配")
        texts[doc.id] = content.decode("utf-8")
    for case in bundle.cases:
        for turn in case.turns:
            if not turn.question.strip() or not turn.reference.strip():
                raise ValueError("问题或参考答案不能为空白")
            rank_metrics(turn.qrels, [])
            used = (
                set(turn.qrels)
                | set(turn.target_documents)
                | {e.document for e in turn.evidence}
            )
            if any(d not in docs or docs[d].group != case.group for d in used):
                raise ValueError("题目引用了范围外或未知文档")
            if any(
                not e.quote.strip() or e.quote not in texts[e.document]
                for e in turn.evidence
            ):
                raise ValueError("支持摘录不在冻结原文中")
            positives = {d for d, grade in turn.qrels.items() if grade > 0}
            if positives != {e.document for e in turn.evidence}:
                raise ValueError("正例文档必须与支持证据相互对应")
            if turn.expected == "refused" and positives:
                raise ValueError("拒答题不应带可答正例")
            if turn.expected == "answered" and not positives:
                raise ValueError("可答题必须有正例证据")
            count = len(set(turn.target_documents))
            if (
                (turn.task == "qa" and count)
                or (turn.task == "compare" and count < 2)
                or (turn.task == "summary" and count < 1)
            ):
                raise ValueError("版本任务的目标文档数量无效")
    return bundle


def question_request(
    case: BenchmarkCase,
    turn_index: int,
    knowledge_base_id: str,
    generations: Mapping[str, str],
    *,
    conversation_id: str | None = None,
) -> dict[str, object]:
    """为真实/chat/stream构造白名单请求；参考答案与证据标签绝不外传。"""
    if turn_index < 0 or turn_index >= len(case.turns):
        raise ValueError("轮次越界")
    if len(case.turns) > 1 and not conversation_id:
        raise ValueError("多轮题从首轮起必须使用本题真实会话")
    turn = case.turns[turn_index]
    options: dict[str, object] = {
        "mode": "hybrid",
        "rerank": True,
        "expand_context": True,
    }
    if turn.product_version:
        options["product_version"] = turn.product_version
    return {
        "question": turn.question,
        "knowledge_base_ids": [knowledge_base_id],
        "options": options,
        "task": turn.task,
        "generation_ids": [generations[d] for d in turn.target_documents],
        "conversation_id": conversation_id,
        "deep_search": False,
    }


def _document_ids(
    sources: Sequence[Mapping[str, Any]], generation_to_document: Mapping[str, str]
) -> list[str]:
    ids: list[str] = []
    for source in sources:
        generation = source.get("generation_id")
        if not isinstance(generation, str) or generation not in generation_to_document:
            raise ValueError("来源代次没有冻结文档映射，不能猜测文件名")
        ids.append(generation_to_document[generation])
    return ids


def _retrieval_ranking(
    turn: Turn,
    capture: Mapping[str, Any] | None,
    generation_to_document: Mapping[str, str],
) -> dict[str, float | int | None] | None:
    # 只有明确成功的检索空列表才计0；未采集和检索失败均为未知。
    if (
        capture is not None
        and capture.get("failure") is None
        and isinstance(capture.get("results"), list)
    ):
        return rank_metrics(
            turn.qrels, _document_ids(capture["results"], generation_to_document)
        )
    return None


def score_record(
    case: BenchmarkCase,
    turn_index: int,
    raw: Mapping[str, Any],
    generation_to_document: Mapping[str, str],
    *,
    retrieval: Mapping[str, Any] | None = None,
    retrieval_variants: Mapping[str, Mapping[str, Any]] | None = None,
    history: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    """消费answer_once的原始记录；排序与最终上下文分别报告，失败不记零分。

    多轮history按顺序传入本题之前的真实answer_once记录。会话归属由采集器保存，
    此处不通过模型生成独立问句，更不使用参考答案拼接对话历史。
    """
    if not 0 <= turn_index < len(case.turns) or len(history) != turn_index:
        raise ValueError("轮次或实际历史记录数量不匹配")
    turn = case.turns[turn_index]
    row: dict[str, Any] = {
        "case_id": case.id,
        "turn": turn_index,
        "stratum": case.stratum,
        "label_source": case.label_source,
        "status": "unknown",
        "inputs": None,
        "annotation": None,
        "retrieval_ranking": None,
        "context_ranking": None,
        "evidence_recall": None,
        "reference": turn.reference,
        "human_review": "pending",
        "failure": raw.get("failure"),
        "factual_reference": turn.reference
        if turn.reference_format == "narrative" and turn.expected == "answered"
        else None,
    }
    row["retrieval_ranking"] = _retrieval_ranking(
        turn, retrieval, generation_to_document
    )
    row["retrieval_variants"] = {
        name: _retrieval_ranking(turn, capture, generation_to_document)
        for name, capture in (retrieval_variants or {}).items()
    }
    answer = raw.get("answer")
    if (
        raw.get("failure")
        or raw.get("http_status") != 200
        or not isinstance(answer, dict)
        or not isinstance(answer.get("answer"), str)
        or not answer["answer"].strip()
    ):
        return row
    question = turn.question
    if history:
        dialogue = []
        for i, previous in enumerate(history):
            if (
                previous.get("failure")
                or previous.get("http_status") != 200
                or not isinstance(previous.get("answer"), dict)
                or not isinstance(previous["answer"].get("answer"), str)
                or not previous["answer"]["answer"].strip()
            ):
                # 当前回答已采集也不能补造历史；保留本轮未知并让其他题继续输出。
                row["failure"] = "incomplete_history"
                return row
            dialogue.append(
                {
                    "question": case.turns[i].question,
                    "answer": previous["answer"]["answer"],
                }
            )
        question = json.dumps(
            {"history": dialogue, "current_question": question}, ensure_ascii=False
        )
    sources = raw["sources"]
    ids = _document_ids(sources, generation_to_document)
    inputs = {
        "question": question,
        "target": answer["answer"],
        "evidence": [dict(s) for s in sources],
    }
    row.update(
        status="prepared",
        inputs=inputs,
        annotation=ResponseAnnotation(
            input_sha256=case_fingerprint(inputs)
        ).model_dump(),
        context_ranking=rank_metrics(turn.qrels, ids),
    )
    row["evidence_recall"] = (
        sum(
            any(
                doc == evidence.document and evidence.quote in source["text"]
                for doc, source in zip(ids[:5], sources[:5], strict=True)
            )
            for evidence in turn.evidence
        )
        / len(turn.evidence)
        if turn.evidence
        else None
    )
    return row


def prepare_records(
    bundle: Bundle,
    records: Sequence[Mapping[str, Any]],
    generation_to_document: Mapping[str, str],
) -> list[dict[str, Any]]:
    """按冻结题目顺序准备评分输入；缺失项保留，实际历史只能来自同题原始记录。"""
    valid = {(case.id, i) for case in bundle.cases for i in range(len(case.turns))}
    documents = {doc.id for doc in bundle.documents}
    if any(
        not key or value not in documents
        for key, value in generation_to_document.items()
    ):
        raise ValueError("代次映射必须指向冻结文档")
    indexed: dict[tuple[str, int], Mapping[str, Any]] = {}
    for record in records:
        key = (record.get("case_id"), record.get("turn"))
        if type(key[1]) is not int or key not in valid or key in indexed:
            raise ValueError("原始结果题目/轮次未知或重复")
        indexed[key] = record
    output = []
    for case in bundle.cases:
        history: list[Mapping[str, Any]] = []
        for i in range(len(case.turns)):
            record = indexed.get((case.id, i), {})
            raw = record.get("raw", {"failure": "not_collected"})
            output.append(
                score_record(
                    case,
                    i,
                    raw,
                    generation_to_document,
                    history=history,
                    retrieval=record.get("retrieval"),
                    retrieval_variants=record.get("retrieval_variants"),
                )
            )
            history.append(raw)
    return output


def main() -> None:
    """离线预检；不会读取凭据或启动任何模型请求。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument(
        "--records", type=Path, help="JSON数组：case_id、turn、raw及可选retrieval"
    )
    parser.add_argument(
        "--bindings", type=Path, help="JSON对象：真实generation_id到冻结document_id"
    )
    parser.add_argument("--output", type=Path, help="新建评分输入文件，拒绝覆盖")
    args = parser.parse_args()
    bundle = load_bundle(args.bundle)
    if any((args.records, args.bindings, args.output)):
        if not all((args.records, args.bindings, args.output)):
            parser.error("--records、--bindings和--output必须一起提供")
        records = json.loads(args.records.read_text(encoding="utf-8"))
        bindings = json.loads(args.bindings.read_text(encoding="utf-8"))
        if not isinstance(records, list) or not isinstance(bindings, dict):
            parser.error("records必须为数组，bindings必须为对象")
        rows = prepare_records(bundle, records, bindings)
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(
                {
                    "bundle_sha256": hashlib.sha256(
                        args.bundle.read_bytes()
                    ).hexdigest(),
                    "records_sha256": hashlib.sha256(
                        args.records.read_bytes()
                    ).hexdigest(),
                    "generation_to_document": bindings,
                    "rows": rows,
                },
                stream,
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
    turns = sum(len(c.turns) for c in bundle.cases)
    factual = sum(
        t.reference_format == "narrative" and t.expected == "answered"
        for c in bundle.cases
        for t in c.turns
    )
    print(
        json.dumps(
            {
                "bundle": bundle.id,
                "documents": len(bundle.documents),
                "cases": len(bundle.cases),
                "turns": turns,
                "purpose": bundle.purpose,
                "model_requests": 0,
                "judge_upper_bound": {
                    "chat": 5 * turns + 4 * factual,
                    "embedding": 2 * turns,
                },
                "human_review": "pending",
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
