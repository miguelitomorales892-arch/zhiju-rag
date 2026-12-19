"""预备课。在 PyCharm 运行本文件，从输出分节找到想观察的那一步。"""

import asyncio
import json
import sys
from pathlib import Path

MANUAL = Path(__file__).resolve().parents[3] / "app/docs/examples/星桥网关运维手册.md"


def inspect_paths() -> None:
    """核对本次进程、工作目录和演示文件，后续只按脚本位置读取手册。"""
    print("Python", sys.executable, sys.version.split()[0])
    print("参数", sys.argv)
    print("工作目录", Path.cwd())
    print("手册", MANUAL, MANUAL.is_file())
    if not MANUAL.is_file():
        raise FileNotFoundError(MANUAL)


def count_requests() -> None:
    """把首次与后续重试分开计数。"""
    print(1 + 3)
    first = 1
    retries = 3
    total = first + retries
    print("maximum requests", total)


def inspect_types(code: int | str) -> None:
    """比较按文字查找和按整数查找。"""
    word = "503"
    allowed = True
    wait = 5.0
    reason = None
    codes = [401, 503]
    rule = {"code": code, "retry": allowed, "wait": wait}
    print(type(code), type(word), type(allowed), type(wait), type(reason))
    print(code == word, str(code) == word)
    print(codes[0], codes[1], len(codes))
    print(rule["code"], rule.get("note"))
    print(word in "HTTP 503", 503 in codes)


def choose_action() -> None:
    """观察每次循环选中的分支。"""
    for code in [503, 401, 418]:
        print("checking", code)
        if code == 503:
            print("retry")
        elif code == 401:
            print("check token")
        else:
            print("unknown")
    print("finished")


def print_rule() -> None:
    """改下面的 needle，再运行看看哪一行会打印。"""
    needle = "HTTP 503"
    with MANUAL.open(encoding="utf-8-sig") as manual:
        for number, line in enumerate(manual, start=1):
            if needle in line:
                print(number, line.strip())


def find_lines(lines: list[str], code: int) -> list[int]:
    """返回所有匹配的行号，找不到时返回空列表。"""
    needle = f"HTTP {code}"
    matches: list[int] = []
    for number, line in enumerate(lines, start=1):
        if needle in line:
            matches.append(number)
    return matches


def search_three_codes() -> None:
    """同一份手册读一次，按不同的状态码分别查找。"""
    path = MANUAL
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    print(path.name, len(lines))
    for code in [503, 401, 418]:
        found = find_lines(lines, code)
        if found:
            print(code, found)
        else:
            print(code, "no match")


class Rule:
    """一条演示规则，记录错误码和重试次数上限。"""

    def __init__(self, code: int, retries: int) -> None:
        self.code = code
        self.retries = retries

    def total_requests(self) -> int:
        """计算把首次请求也算上的总次数上限。"""
        return 1 + self.retries


def compare_rules() -> None:
    """让两个实例分别使用自己的次数。"""
    first = Rule(503, 3)
    second = Rule(401, 0)
    print(first.code, first.total_requests())
    print(second.code, second.total_requests())


def compare_read_results() -> None:
    """区分内容未命中和文件未读到。"""
    path = MANUAL
    for candidate in [path, path / "missing.md"]:
        try:
            text = candidate.read_text(encoding="utf-8-sig")
        except OSError as error:
            print("read failed", type(error).__name__)
        else:
            print("read ok", "HTTP 418" in text)


def round_trip_json() -> None:
    """让同一条记录依次变成字典、文本、字典。"""
    result = {"code": 503, "lines": [9], "retry": True, "error": None}
    wire = json.dumps(result, ensure_ascii=False)
    restored = json.loads(wire)
    print(type(result), type(wire), type(restored))
    print(wire)
    print(restored["lines"][0], restored == result)


async def lookup(ready: asyncio.Event) -> None:
    """任务甲暂停等待，直到主任务发出信号。"""
    print("A starts")
    await ready.wait()
    print("A resumes")


async def alternate() -> None:
    """安排两个任务，观察执行顺序。"""
    ready = asyncio.Event()
    job = asyncio.create_task(lookup(ready))
    await asyncio.sleep(0)
    print("B runs")
    ready.set()
    await job
    print("finished")


if __name__ == "__main__":
    print("0.1 位置")
    inspect_paths()
    print("0.2 请求次数")
    count_requests()
    print("0.3 数据类型和条件")
    inspect_types(503)
    choose_action()
    print("0.4 逐行读取")
    print_rule()
    print("0.5 函数与对象")
    search_three_codes()
    compare_rules()
    print("0.6 文件异常")
    compare_read_results()
    print("0.7 JSON")
    round_trip_json()
    print("0.8 交替执行")
    asyncio.run(alternate())
