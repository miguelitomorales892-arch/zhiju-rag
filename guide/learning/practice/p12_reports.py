"""只读 S15 已有报告。无本机记录时提示手算，不启动服务或重新评阅。"""

import json
import math
from collections import Counter
from itertools import pairwise
from pathlib import Path
from statistics import mean
from typing import Literal, NotRequired, TypedDict

ROOT = Path(__file__).resolve().parents[3] / ".local" / "verification" / "s15"
RUNS = ("v231-tech", "v231-tech-20261218", "dual-tech-20261218")


class Turn(TypedDict):
    """只声明本练习使用的日志字段，不输出原问、回答和评语。"""

    first: float | None
    request_id: str
    evidence: list[dict[str, str]]
    citation_ids: list[str]
    claims: int
    cited: int
    supported: int


class Case(TypedDict):
    id: str
    split: str
    category: str
    turns: list[Turn]
    initial: float | None
    recall: float | None
    visible: float | None
    ok: bool
    complete: bool
    joint: NotRequired[bool]


def summarize(folder: Path) -> dict[str, Case]:
    """实验 2。质量只用独立组，首字时间用正式两组所有轮次。"""
    path = folder / "results.json"
    rows: list[Case] = json.loads(path.read_text(encoding="utf-8"))
    cases = [c for c in rows if c["split"] == "accept"]
    by_id = {c["id"]: c for c in cases}
    if len(by_id) != len(cases) or len(cases) != 100:
        raise ValueError("独立组题号重复或数量异常")
    answerable = [c for c in cases if c["category"] != "absent"]
    initial = [c["initial"] for c in answerable if c["initial"] is not None]
    visible = [c["visible"] for c in answerable if c["visible"] is not None]
    if len(initial) != 80 or len(visible) != 80:
        raise ValueError("可答组召回记录不完整")
    turns = [t for c in rows for t in c["turns"]]
    first = sorted(t["first"] for t in turns if t["first"] is not None)
    if not first:
        raise ValueError("无首字记录，P95 不适用")
    index = math.ceil(0.95 * len(first)) - 1
    correct = sum(c["ok"] for c in cases)
    complete = sum(c["complete"] for c in cases)
    within = sum(ms <= 8000 for ms in first)
    print(folder.name, "独立组", len(cases), "答对", correct, "完整", complete)
    print("初排", mean(initial), "入模", mean(visible))
    print("正式轮次", len(turns), "有首字", len(first), "P95 毫秒", first[index])
    print("8 秒以内有首字", within)
    return by_id


def joint_evidence(cases: dict[str, Case]) -> None:
    """实验 3。引用比例按全部独立轮次，联合取证按指定会话。"""
    turns = [t for c in cases.values() for t in c["turns"]]
    claims = sum(t["claims"] for t in turns)
    cited = sum(t["cited"] for t in turns)
    supported = sum(t["supported"] for t in turns)
    if not 0 <= supported <= cited <= claims or cited == 0:
        raise ValueError("引用计数异常或分母为零")
    print("应引、已引、有支持", claims, cited, supported)
    print(f"支持率 {supported / cited:.2%}，覆盖率 {supported / claims:.2%}")
    joint = [c for c in cases.values() if c["joint"]]
    failed = [c for c in joint if not c["complete"]]
    print("联合取证", len(joint), "完整", len(joint) - len(failed))
    for case in failed:
        print("未完整通过", case["id"], "语义通过", case["ok"])
        print("初排、重排、入模", case["initial"], case["recall"], case["visible"])


def inspect_ranking(folder: Path, case: Case) -> None:
    """实验 4。单轮样题按请求编号定位，按代次映射到匿名资料代号。"""
    turn = case["turns"][0]
    with (folder / "build/indexes.jsonl").open(encoding="utf-8") as rows:
        docs = {d["generation_id"]: d["id"] for d in map(json.loads, rows)}
    with (folder / "low/trace.jsonl").open(encoding="utf-8") as rows:
        trace = next(
            (r for r in map(json.loads, rows) if r["request_id"] == turn["request_id"]),
            None,
        )
    if trace is None:
        raise ValueError("样题未匹配到检索记录")
    ranked = trace["candidates"]
    initial = sorted(ranked, key=lambda hit: hit["rank"])
    print("题号", case["id"])
    for title, group in [("初排", initial[:5]), ("重排", ranked[:5])]:
        print(title, [(h["rank"], docs[h["generation_id"]]) for h in group])
    evidence = [(e["id"], docs[e["generation_id"]]) for e in turn["evidence"]]
    print("入模", evidence)
    print("实际引用", turn["citation_ids"])
    print("应引、已引、有支持", turn["claims"], turn["cited"], turn["supported"])


def compare(
    old: dict[str, Case],
    new: dict[str, Case],
    field: Literal["ok", "complete"],
) -> None:
    """12.11 同题配对。先查键集合，再按题号比较。"""
    if old.keys() != new.keys():
        raise ValueError("两次题号不一致，停止配对")
    pairs = Counter((old[key][field], new[key][field]) for key in old)
    print(field, "两次均过、退步、改善、两次均未过")
    print(
        pairs[True, True], pairs[True, False], pairs[False, True], pairs[False, False]
    )


def cross_page(path: Path) -> None:
    """实验档案 B8。让同一轮的证据充分性和结束原因出现在同一个格里。"""
    rows = json.loads(path.read_text(encoding="utf-8"))
    paired = [c for c in rows if "v22_cross_page" in c["groups"]]
    wrong = [c["versions"]["low"] for c in paired if not c["versions"]["low"]["ok"]]
    counts = Counter((r["full"], r["finish"]) for r in wrong)
    print("跨页配对", len(paired), "语义未通过", len(wrong))
    for full in (0, 1):
        print(
            "full", full, "stop", counts[full, "stop"], "length", counts[full, "length"]
        )


def main() -> None:
    """允许只保留部分历史记录，任一缺失都不以模拟成绩补齐。"""
    snapshots: dict[str, dict[str, Case]] = {}
    for name in RUNS:
        folder = ROOT / name
        if (folder / "results.json").is_file():
            snapshots[name] = summarize(folder)
        else:
            print(name, "未随学习包提供，按第 12.7 节表格手算。")

    dual = ROOT / RUNS[2]
    if RUNS[2] in snapshots:
        cases = snapshots[RUNS[2]]
        joint_evidence(cases)
        if (dual / "build/indexes.jsonl").is_file() and (
            dual / "low/trace.jsonl"
        ).is_file():
            inspect_ranking(dual, cases["ops14"])
            inspect_ranking(dual, cases["ops19"])
        else:
            print("缺少检索轨迹，按第 12.8 节实验 4 的三行表格练习。")
    else:
        print("请用第 12.8 节的联合取证数和排名表手算。")

    for left, right in pairwise(RUNS):
        if left in snapshots and right in snapshots:
            print(left, "→", right)
            compare(snapshots[left], snapshots[right], "ok")
            compare(snapshots[left], snapshots[right], "complete")
        else:
            print("缺少配对批次，按第 12.11 节四格数据验算。")

    pdf = ROOT / "v23-final/results.json"
    if pdf.is_file():
        cross_page(pdf)
    else:
        print("无本机 PDF 记录，请按实验档案 B8 的交叉表手算。")


if __name__ == "__main__":
    main()
