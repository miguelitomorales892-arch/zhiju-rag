"""无需凭据的公开演示：真实排序公式、模拟语义分数和未知状态报告。"""

import argparse
import html
import json
from pathlib import Path
from typing import Any

from evaluation.ranking import rank_metrics
from evaluation.reporting import Measurement, summarize_series


def demo_report() -> dict[str, Any]:
    """使用明确标记的虚构结果演示报告；不调用Ragas模型、不冒充产品成绩。"""
    expected = ["version-1", "version-2", "refusal-1"]
    ranked = rank_metrics(
        {"sdk-old": 1, "sdk-new": 2}, ["irrelevant", "sdk-new", "sdk-old"]
    )
    return {
        "schema": "zhiju-evaluation-report-v1",
        "run_kind": "offline_demonstration",
        "warning": "仅演示统计与格式。语义分数为手工构造，不是模型或产品实测结果。",
        "model_requests": 0,
        "stratum": "synthetic_example",
        "expected_ids": expected,
        "ranking_example": ranked,
        "metrics": [
            summarize_series(
                "answer_relevancy",
                expected,
                [
                    Measurement(sample_id="version-1", status="measured", value=0.8),
                    Measurement(
                        sample_id="refusal-1",
                        status="not_applicable",
                        reason="pure refusal",
                    ),
                ],
                source="ai_assisted",
            )
        ],
        "human_review": "pending",
        "acceptance": "not_evaluated",
    }


def write_report(directory: Path, report: dict[str, Any]) -> None:
    """创建新目录保存JSON与转义HTML；不覆盖已有原始结果。"""
    directory.mkdir(parents=True, exist_ok=False)
    serialized = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    (directory / "report.json").write_text(serialized, encoding="utf-8")
    summary_rows = []
    for stratum, metrics in report.get("summaries", {}).items():
        for name, metric in metrics.items():
            values = [
                stratum,
                name,
                metric.get("total"),
                metric.get("measured"),
                metric.get("unknown"),
                metric.get("not_applicable"),
                metric.get("coverage"),
                metric.get("mean"),
            ]
            summary_rows.append(
                "<tr>"
                + "".join(
                    "<td>"
                    + html.escape(
                        "—"
                        if v is None
                        else f"{v:.4f}"
                        if isinstance(v, float)
                        else str(v)
                    )
                    + "</td>"
                    for v in values
                )
                + "</tr>"
            )
    table = (
        "<h2>分层指标</h2><div class='scroll'><table><thead><tr>"
        + "".join(
            f"<th>{name}</th>"
            for name in (
                "数据层",
                "指标/配置",
                "总数",
                "已评",
                "未知",
                "不适用",
                "覆盖率",
                "已评均值",
            )
        )
        + "</tr></thead><tbody>"
        + "".join(summary_rows)
        + "</tbody></table></div>"
        if summary_rows
        else ""
    )
    status = html.escape(str(report.get("run_kind", "unknown")))
    warning = html.escape(
        str(
            report.get(
                "warning", "自动分数仅作诊断；人工复核和最终验收状态见完整记录。"
            )
        )
    )
    document = (
        "<!doctype html><html lang='zh'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>知据评价报告</title><style>body{max-width:1200px;margin:40px auto;padding:0 20px;font:16px/1.6 sans-serif;color:#19283b;background:#fafbfd}"
        "pre{white-space:pre-wrap;overflow-wrap:anywhere}table{border-collapse:collapse;width:100%;background:white}"
        "td,th{padding:10px;text-align:left;border-bottom:1px solid #dbe2eb;font-size:14px}th{background:#eaf0f8}.scroll{overflow:auto}"
        ".notice{padding:16px;background:#eaf0f8;border-left:4px solid #3565a5}details{margin-top:24px}</style>"
        "<h1>知据评价报告</h1><p>运行类型："
        + status
        + "</p><p class='notice'>"
        + warning
        + "</p>"
        + table
        + "<details><summary>完整记录与审计字段（JSON）</summary><pre>"
        + html.escape(serialized)
        + "</pre></details></html>"
    )
    (directory / "report.html").write_text(document, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_report(args.output, demo_report())
    print("离线演示报告已生成，模型请求0；其中模拟分数不代表产品质量。")


if __name__ == "__main__":
    main()
