"""第 12 章实验 1 和档案 A6。只调用本地评分器和受限计算器。"""

import sys
from pathlib import Path

from zhiju.chat.calculations import render_calculations


def score_examples() -> None:
    """给排序、摘录和耗时三种评分函数各一份小输入。"""
    # evaluation 与 src 同级。从脚本位置找项目，避免依赖 IDE 的工作目录。
    backend = Path(__file__).resolve().parents[3] / "app" / "backend"
    if not (backend / "evaluation" / "ranking.py").is_file():
        raise FileNotFoundError("请保留学习套件中的 app/backend/evaluation 目录")
    sys.path.insert(0, str(backend))
    try:
        from evaluation.acceptance import latency_summary
        from evaluation.ranking import rank_metrics
        from evaluation.run_acceptance import score_sources
    finally:
        sys.path.pop(0)

    grades = {"A": 3, "B": 1, "C": 0}
    retrieved = ["C", "C", "B", "A"]
    scores = rank_metrics(grades, retrieved, k=3)
    print("文档排序", scores)

    turn = {
        "evidence_groups": [
            [{"source_id": "A", "quote": "retry=3"}],
            [
                {"source_id": "B", "quote": "wait=5"},
                {"source_id": "B2", "quote": "delay=5"},
            ],
        ]
    }
    seen = [
        {"filename": "A.md", "text": "retry=3"},
        {"filename": "B.md", "text": "index"},
    ]
    before = score_sources(turn, seen)
    seen.append({"filename": "B2.md", "text": "delay=5"})
    after = score_sources(turn, seen)
    print("补入 B2 前后", before, after)
    elapsed = [100, 150, 250, 400, 1200]
    timing = latency_summary(elapsed, failures=1, timeouts=1)
    print("请求耗时", timing)


def calculate_examples() -> None:
    """比较普通正文、委托代算与错误输入。"""
    samples = [
        "{{=coverage(4,23,10,6)}}",
        "{{=coverage(0,10,10,6)}}",
        "36+6+7=48",
        "{{=36+6+7}}",
        "{{=coverage(4,23,0,6)}}",
    ]
    for text in samples:
        try:
            result = render_calculations(text)
        except ValueError as error:
            result = type(error).__name__
        print(text, "=>", result)


if __name__ == "__main__":
    score_examples()
    calculate_examples()
