"""产品评价批次入口。默认离线，仅在冻结授权通过后启用模型评分。"""

import argparse
import asyncio
import hashlib
import json
import os
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from importlib.metadata import version
from pathlib import Path
from typing import Any, Final

import httpx

from evaluation.batch_budget import BatchBudget
from evaluation.budget_transport import BudgetTransport
from evaluation.demo import write_report
from evaluation.product_benchmark import Bundle, load_bundle
from evaluation.quality_protocol import ResponseAnnotation, case_fingerprint
from evaluation.ragas_evaluation import RagasConfig, save_exclusive
from evaluation.ragas_product import (
    EmbeddingConfig,
    _valid_endpoint,
    score_product_metric,
)
from evaluation.ragas_protocol import score_response_faithfulness
from evaluation.reporting import (
    METRICS,
    Measurement,
    summarize_series,
    validate_review_binding,
)

CAPS = {"chat": 272, "embedding": 80}
SEMANTIC: Final = ("faithfulness", "answer_relevancy", "factual_correctness")
TransportFactory = Callable[[], httpx.AsyncBaseTransport]


def _digest(data: object) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def _observation(
    sample_id: str,
    value: float | None,
    *,
    reason: str = "未采集或未评分",
    excluded: bool = False,
) -> dict[str, Any]:
    return Measurement(
        sample_id=sample_id,
        value=value,
        status="not_applicable"
        if excluded
        else "unknown"
        if value is None
        else "measured",
        reason=reason if value is None else None,
    ).model_dump()


def _summaries(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    summaries: dict[str, Any] = {}
    for stratum in ("public", "chatchat", "business"):
        selected = [row for row in rows if row["stratum"] == stratum]
        ids = [row["sample_id"] for row in selected]
        series = {name for row in selected for name in row["metrics"]}
        summaries[stratum] = {
            name: summarize_series(
                name.rsplit("/", 1)[-1],
                ids,
                [
                    Measurement.model_validate(row["metrics"][name])
                    for row in selected
                    if name in row["metrics"]
                ],
                source=METRICS[name.rsplit("/", 1)[-1]][2],
            )
            for name in sorted(series)
        }
    return summaries


def _prepare(
    bundle: Bundle,
    prepared: Sequence[Mapping[str, Any]],
    annotations: Mapping[str, Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, ResponseAnnotation]]:
    expected = {
        (case.id, index): (case, turn)
        for case in bundle.cases
        for index, turn in enumerate(case.turns)
    }
    indexed = {}
    for row in prepared:
        key = row.get("case_id"), row.get("turn")
        if type(key[1]) is not int or key not in expected or key in indexed:
            raise ValueError("评分题目或轮次不属于冻结范围，或记录重复")
        indexed[key] = row
    if indexed.keys() != expected.keys():
        raise ValueError("评分输入必须覆盖全部冻结轮次")
    reviews: dict[str, ResponseAnnotation] = {}
    output = []
    for key, (case, turn) in expected.items():
        row = indexed[key]
        sample_id = f"{case.id}:{key[1]}"
        factual = (
            turn.reference
            if turn.reference_format == "narrative" and turn.expected == "answered"
            else None
        )
        if (
            row["reference"],
            row["factual_reference"],
            row["stratum"],
            row["label_source"],
        ) != (
            turn.reference,
            factual,
            case.stratum,
            case.label_source,
        ):
            raise ValueError("准备记录的标签与冻结题集不一致")
        inputs = row["inputs"]
        binding = None
        if row["status"] not in ("prepared", "unknown") or (
            row["status"] == "prepared"
        ) != (inputs is not None):
            raise ValueError("准备状态与评分输入不一致")
        if inputs is not None:
            annotation = ResponseAnnotation.model_validate(
                annotations.get(sample_id, row["annotation"])
            )
            if annotation.input_sha256 != case_fingerprint(inputs):
                raise ValueError("回答类型标注未绑定当前输入")
            reviews[sample_id] = annotation
            binding = validate_review_binding(inputs, turn.reference)
        elif row["annotation"] is not None or sample_id in annotations:
            raise ValueError("缺失评分输入时不能使用回答类型标注")
        refusal = (
            sample_id in reviews and reviews[sample_id].response_kind == "pure_refusal"
        )
        metrics = {
            name: _observation(
                sample_id,
                None,
                excluded=refusal,
                reason="纯拒答单独复核"
                if refusal
                else "没有冻结叙述参考答案"
                if name == "factual_correctness" and factual is None
                else "等待评分或回答类型复核",
            )
            for name in SEMANTIC
        }
        # 独立检索、生成上下文和检索变体分别建序列，缺失值保留。
        rankings = {
            "retrieval": row["retrieval_ranking"],
            "context": row["context_ranking"],
            **{
                f"retrieval_variant/{name}": value
                for name, value in row.get("retrieval_variants", {}).items()
            },
        }
        positive = any(grade > 0 for grade in turn.qrels.values())
        for branch, ranked in rankings.items():
            for metric, key_name in (
                ("ndcg", "ndcg"),
                ("mrr", "mrr"),
                ("document_recall", "recall"),
            ):
                metrics[f"{branch}/{metric}"] = _observation(
                    sample_id,
                    ranked[key_name] if ranked is not None else None,
                    excluded=not positive,
                    reason="无正例文档" if not positive else "未采集排序",
                )
        metrics["context/evidence_recall"] = _observation(
            sample_id,
            row["evidence_recall"],
            excluded=not turn.evidence,
            reason="无冻结支持摘录" if not turn.evidence else "未采集上下文",
        )
        output.append(
            {
                "sample_id": sample_id,
                "case_id": case.id,
                "turn": key[1],
                "stratum": case.stratum,
                "label_source": case.label_source,
                "annotation": reviews[sample_id].model_dump()
                if sample_id in reviews
                else None,
                "metrics": metrics,
                "rankings": rankings,
                "receipts": {},
                "manual_review": {"status": "pending", "binding_sha256": binding},
                "collection_failure": row["failure"],
            }
        )
    if set(annotations) - reviews.keys():
        raise ValueError("存在未绑定轮次的标注")
    # 在任何模型请求前验证所有确定性分值范围及系列归属。
    _summaries(output)
    return output, reviews


def _bound_artifact(authorization: Mapping[str, Any], name: str) -> bytes:
    path = Path(authorization.get(f"{name}_path", ""))
    if not path.is_absolute() or not path.is_file():
        raise ValueError(f"授权工件 {name} 不存在")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != authorization.get(f"{name}_sha256"):
        raise ValueError(f"授权工件 {name} 摘要不匹配")
    return content


def _authorize(
    path: Path, bundle_path: Path, bundle_sha: str, prepared_sha: str, bundle: Bundle
) -> dict[str, Any]:
    if path.resolve() != bundle_path.resolve().with_name("authorization.json"):
        raise ValueError("评分授权必须位于冻结题集旁")
    authorization: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    components = authorization.get("component_caps", {})
    if (
        authorization.get("step4_verified") is not True
        or authorization.get("condition") != "step4_complete_and_verified"
        or authorization.get("bundle_sha256") != bundle_sha
        or authorization.get("maximum_physical_requests") != 799
        or components.get("judge_chat") != CAPS["chat"]
        or components.get("judge_embedding") != CAPS["embedding"]
        or sum(components.values()) != 799
    ):
        raise ValueError("当前批次没有通过第四步检查的匹配授权")
    verification = json.loads(_bound_artifact(authorization, "step4_verification"))
    canonical = Path(verification.get("canonical_bundle_path", ""))
    if not canonical.is_absolute() or canonical.resolve() != bundle_path.resolve():
        raise ValueError("评分只能使用第四步核验绑定的原始题集路径")
    source_hashes = verification.get("source_sha256")
    if not isinstance(source_hashes, dict) or not source_hashes:
        raise ValueError("第四步报告缺少代码快照")
    for name, expected_hash in source_hashes.items():
        source_path = Path(name)
        if (
            not source_path.is_absolute()
            or not source_path.is_file()
            or hashlib.sha256(source_path.read_bytes()).hexdigest() != expected_hash
        ):
            raise ValueError("第四步复核后代码或锁文件发生变化")
    prepared_artifact = json.loads(_bound_artifact(authorization, "prepared"))
    capture_report = json.loads(_bound_artifact(authorization, "capture_report"))
    records_sha = prepared_artifact.get("records_sha256")
    expected_capture = {
        "status": "capture_complete",
        "cases": len(bundle.cases),
        "turns": sum(len(case.turns) for case in bundle.cases),
        "documents": len(bundle.documents),
    }
    if (
        any(capture_report.get(key) != value for key, value in expected_capture.items())
        or capture_report.get("product_counts", {}).get("stopped") != "capture_complete"
    ):
        raise ValueError("评分需要与冻结题集匹配的完整产品采集")
    if (
        prepared_artifact.get("bundle_sha256") != bundle_sha
        or _digest(prepared_artifact.get("rows")) != prepared_sha
        or not isinstance(records_sha, str)
        or len(records_sha) != 64
        or capture_report.get("records_sha256") != records_sha
    ):
        raise ValueError("评分输入与授权的真实采集结果不一致")
    return authorization


def _transport(
    factory: TransportFactory | None,
    budget: BatchBudget,
    kind: str,
    namespace: str,
) -> BudgetTransport:
    return BudgetTransport(
        factory() if factory else httpx.AsyncHTTPTransport(retries=0),
        budget,
        kind,
        f"{namespace}/{kind}",
    )


async def _score(
    prepared: Sequence[Mapping[str, Any]],
    rows: list[dict[str, Any]],
    reviews: Mapping[str, ResponseAnnotation],
    output: Path,
    budget: BatchBudget,
    chat: RagasConfig,
    embedding: EmbeddingConfig,
    chat_factory: TransportFactory | None,
    embedding_factory: TransportFactory | None,
) -> None:
    indexed = {(row["case_id"], row["turn"]): row for row in prepared}
    for index, row in enumerate(rows):
        sample_id = row["sample_id"]
        annotation = reviews.get(sample_id)
        if annotation is None or annotation.response_kind != "answer":
            continue
        item = indexed[row["case_id"], row["turn"]]
        inputs = item["inputs"]
        for metric in SEMANTIC:
            if metric == "faithfulness" and not inputs["evidence"]:
                continue
            if metric == "factual_correctness" and item["factual_reference"] is None:
                continue
            namespace = f"{index}/{metric}"
            directory = output / "raw" / namespace
            row["receipts"][metric] = {"directory": str(directory.relative_to(output))}
            chat_transport = _transport(chat_factory, budget, "chat", namespace)
            if metric == "faithfulness":
                raw = await score_response_faithfulness(
                    inputs,
                    annotation,
                    chat,
                    directory,
                    transport=chat_transport,
                )
                value, reason = raw["metric"]["value"], raw["metric"]["reason"]
            else:
                embedding_transport = (
                    _transport(embedding_factory, budget, "embedding", namespace)
                    if metric == "answer_relevancy"
                    else None
                )
                raw = await score_product_metric(
                    inputs,
                    annotation,
                    chat,
                    directory,
                    metric="answer_relevancy"
                    if metric == "answer_relevancy"
                    else "factual_correctness",
                    reference=item["factual_reference"],
                    embedding=embedding,
                    transport=chat_transport,
                    embedding_transport=embedding_transport,
                )
                value, reason = raw["score"], raw.get("reason") or raw.get("failure")
            receipt = row["receipts"][metric]
            receipt["local_attempts"] = raw["requests"]
            receipt["result"] = str((directory / "result.json").relative_to(output))
            if metric == "faithfulness":
                raw = json.loads(
                    (directory / "official/result.json").read_text(encoding="utf-8")
                )
                receipt["usage"] = {"chat": raw["usage"]}
            else:
                receipt["usage"] = raw.get("usage", {})
            row["metrics"][metric] = _observation(
                sample_id, value, reason=reason or "官方评分未完成"
            )
            if raw["fatal"] or budget.snapshot()["stopped"] is not None:
                budget.stop("judge_failure")
                return


def _usage(
    rows: Sequence[dict[str, Any]], physical_requests: Mapping[str, int]
) -> dict[str, Any]:
    """聚合供应商已报告用量；其余按物理请求数保留未知覆盖。"""
    totals = {}
    for kind, requested in physical_requests.items():
        reports = [
            usage
            for row in rows
            for receipt in row["receipts"].values()
            for usage in receipt.get("usage", {}).get(kind, [])
            if isinstance(usage, dict)
        ]
        counters = {}
        for field in ("prompt_tokens", "completion_tokens", "total_tokens"):
            values = [
                report[field]
                for report in reports
                if type(report.get(field)) is int and report[field] >= 0
            ]
            counters[field] = {
                "reported_sum": sum(values) if values else None,
                "reported_requests": len(values),
                "unknown_requests": requested - len(values),
            }
        totals[kind] = counters
    return totals


async def score_batch(
    bundle_path: Path,
    prepared: Sequence[Mapping[str, Any]],
    annotations: Mapping[str, Mapping[str, Any]],
    output: Path,
    *,
    authorization_path: Path | None = None,
    chat: RagasConfig | None = None,
    embedding: EmbeddingConfig | None = None,
    chat_transport_factory: TransportFactory | None = None,
    embedding_transport_factory: TransportFactory | None = None,
) -> dict[str, Any]:
    """按 case_id:turn 接收回答类型标注。传入授权路径才执行真实评分。"""
    # 冻结调用方提供的可变输入，等待网络结果期间仍使用预检版本。
    prepared = deepcopy(prepared)
    bundle = load_bundle(bundle_path)
    rows, reviews = _prepare(bundle, prepared, annotations)
    bundle_sha = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    metadata: dict[str, Any] = {
        "bundle_sha256": bundle_sha,
        "prepared_sha256": _digest(prepared),
        "annotations_sha256": _digest(
            {key: value.model_dump() for key, value in reviews.items()}
        ),
        "ragas": version("ragas"),
        "scorer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    budget = None
    if authorization_path is not None:
        authorization = _authorize(
            authorization_path,
            bundle_path,
            bundle_sha,
            metadata["prepared_sha256"],
            bundle,
        )
        if (
            chat is None
            or embedding is None
            or not chat.api_key
            or not embedding.api_key
        ):
            raise ValueError("执行需要显式的Chat和Embedding配置及凭据")
        if (
            chat.model not in ("qwen3.7-plus", "deepseek-flash")
            or chat.max_output_tokens != 4096
            or not embedding.model.strip()
            or metadata["ragas"] != "0.4.3"
        ):
            raise ValueError("模型、配置或Ragas版本不匹配")
        _valid_endpoint(chat.base_url)
        _valid_endpoint(embedding.base_url)
        metadata["authorization_sha256"] = _digest(authorization)
        scoring_config = {
            "chat": {
                "model": chat.model,
                "base_url": chat.base_url,
                "max_output_tokens": chat.max_output_tokens,
            },
            "embedding": {"model": embedding.model, "base_url": embedding.base_url},
        }
        if scoring_config != authorization.get("scoring_config"):
            raise ValueError("模型配置与冻结授权不一致")
        metadata["config_sha256"] = _digest(scoring_config)
        metadata["config"] = scoring_config
    output.mkdir(parents=True, exist_ok=False)
    save_exclusive(output / "manifest.json", metadata)
    try:
        if (
            authorization_path is not None
            and chat is not None
            and embedding is not None
        ):
            # 账本绑定授权所在目录，换输出目录也不会重新获得预算。
            budget = BatchBudget.create(
                bundle_path.resolve().parent / "judge-budget.sqlite3",
                CAPS,
                manifest_sha256=_digest(metadata),
            )
            await _score(
                prepared,
                rows,
                reviews,
                output,
                budget,
                chat,
                embedding,
                chat_transport_factory,
                embedding_transport_factory,
            )
    except asyncio.CancelledError:
        if budget is not None:
            budget.stop("cancelled")
        raise
    except Exception:
        if budget is not None:
            budget.stop("scoring_error")
        raise
    finally:
        report: dict[str, Any] = {
            "schema": "zhiju-product-evaluation-v1",
            "run_kind": "dry_run" if authorization_path is None else "product_scoring",
            "manifest": metadata,
            "budget": budget.snapshot()
            if budget
            else {"caps": CAPS, "used": {"chat": 0, "embedding": 0}},
            "rows": rows,
            "summaries": _summaries(rows),
            "human_review": "pending",
            "acceptance": "not_evaluated",
        }
        report["usage"] = _usage(rows, report["budget"]["used"])
        report["cost"] = {"status": "unknown", "reason": "no_verified_price_snapshot"}
        write_report(output / "report", report)
    return report


def main() -> None:
    """读取 prepare_records 工件，默认只生成离线报告。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("prepared", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--annotations", type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--authorization", type=Path)
    args = parser.parse_args()
    if args.execute != (args.authorization is not None):
        parser.error("--execute 和 --authorization 必须同时提供")
    prepared = json.loads(args.prepared.read_text(encoding="utf-8"))
    if (
        prepared["bundle_sha256"]
        != hashlib.sha256(args.bundle.read_bytes()).hexdigest()
    ):
        parser.error("准备工件的题集哈希不匹配")
    annotations = (
        json.loads(args.annotations.read_text(encoding="utf-8"))
        if args.annotations
        else {}
    )
    chat = embedding = None
    if args.execute:
        try:
            chat = RagasConfig(
                os.environ["S15_JUDGE_CHAT_MODEL"],
                os.environ["S15_JUDGE_CHAT_BASE_URL"],
                os.environ["S15_JUDGE_CHAT_API_KEY"],
            )
            embedding = EmbeddingConfig(
                os.environ["S15_JUDGE_EMBEDDING_MODEL"],
                os.environ["S15_JUDGE_EMBEDDING_BASE_URL"],
                os.environ["S15_JUDGE_EMBEDDING_API_KEY"],
            )
        except KeyError as exc:
            parser.error(f"缺少评分器环境配置 {exc.args[0]}")
    report = asyncio.run(
        score_batch(
            args.bundle,
            prepared["rows"],
            annotations,
            args.output,
            authorization_path=args.authorization,
            chat=chat,
            embedding=embedding,
        )
    )
    print(json.dumps(report["budget"], ensure_ascii=False))
    if report["budget"].get("stopped"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
