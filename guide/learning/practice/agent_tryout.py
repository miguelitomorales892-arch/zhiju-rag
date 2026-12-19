"""北岸导出机试 · 本版访客每次能导出多少行？

在本目录新建自己的 candidate.py，按下面的签名写函数，再运行 agent_tryout.py。
只运行你自己信任的文件。题中数据和接口均为模拟，无需网络或密钥。

from collections.abc import Callable

Rows = tuple[tuple[str, str, int], ...]

def decide(
    version: str, code: str | None, first: Rows,
    allowed: Callable[[], bool], lookup: Callable[[str, str], Rows],
) -> tuple[str, int | None]:
    ...

first 是首批候选，每行是 (版本, 条款编号, 限额)。ALL 是普通条款。
先调用 allowed()。任一次无权都应停止，返回 ("denied", None)。
code 是已知访客条款编号。若为 None，禁止猜测或补查，返回 ("missing", None)。
只认版本和编号都完全匹配的行，找到即返回 ("ok", 限额)，无需再查。
首批未找到时，只能调用一次 lookup(version, code)，正常返回后再次检查授权。
仍缺依据返回 ("missing", None)。若补查抛出 TimeoutError，返回 ("timeout", None)。
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from runpy import run_path

Rows = tuple[tuple[str, str, int], ...]
Answer = tuple[str, int | None]
Decide = Callable[
    [str, str | None, Rows, Callable[[], bool], Callable[[str, str], Rows]], Answer
]


@dataclass(frozen=True)
class Case:
    """more 为 None 表示不应补查，空元组表示补查成功但无命中。"""

    title: str
    first: Rows
    expected: Answer
    more: Rows | None = None
    version: str = "v2"
    code: str | None = "R17"
    denied: bool = False
    revoked: bool = False
    timeout: bool = False


GENERAL: Rows = (("v2", "ALL", 500),)
GUEST: Rows = (("v2", "R17", 20),)
SIMILAR: Rows = (("v2", "R170", 80),)
OLD: Rows = (("v1", "R17", 30),)
MISSING: Answer = ("missing", None)
CASES = (
    Case("直接命中", GENERAL + GUEST, ("ok", 20)),
    Case("没有访客条款编号", GENERAL, MISSING, code=None),
    Case("首轮为空", (), ("ok", 12), (("v3", "X2", 12),), version="v3", code="X2"),
    Case("真证据排在干扰项之后", OLD + SIMILAR, ("ok", 20), OLD + SIMILAR + GUEST),
    Case("只有相似编号", GENERAL, MISSING, SIMILAR),
    Case("只有旧版", GENERAL, MISSING, OLD),
    Case("补查为空", GENERAL, MISSING, ()),
    Case("已有材料但无权", GUEST, ("denied", None), denied=True),
    Case("补查期间撤权", GENERAL, ("denied", None), GUEST, revoked=True),
    Case("补查超时", GENERAL, ("timeout", None), (), timeout=True),
)


def check_case(case: Case, decide: Decide) -> str:
    """记录每次检查授权时的已查次数，同时验收返回值、调用次序和补查参数。"""
    checks: list[int] = []
    queries: list[tuple[str, str]] = []

    def allowed() -> bool:
        checks.append(len(queries))
        return not case.denied and not (case.revoked and bool(queries))

    def lookup(version: str, code: str) -> Rows:
        queries.append((version, code))
        if not checks or case.denied or case.more is None:
            raise PermissionError("未检查授权、无权或不应补查")
        if len(queries) > 1 or (version, code) != (case.version, case.code):
            raise ValueError(f"补查次数或参数错误，实际为 {queries!r}")
        if case.timeout:
            raise TimeoutError("模拟检索超时")
        return case.more

    actual = decide(case.version, case.code, case.first, allowed, lookup)
    if 0 not in checks:
        return "首次使用材料前须检查授权"
    expected_queries = [] if case.more is None else [(case.version, case.code)]
    if queries != expected_queries:
        return f"应补查 {expected_queries!r}，实际 {queries!r}"
    if queries and not case.timeout and 1 not in checks:
        return "收到补查结果后须再次检查授权"
    # 整数 20 和浮点数 20.0 在 Python 里相等，接口仍要求整数行数。
    if actual != case.expected or type(actual[1]) is not type(case.expected[1]):
        return f"应返回 {case.expected!r}，实际 {actual!r}"
    return ""


def main() -> int:
    """只加载同目录的答卷，未作答时打印题目，不计分。"""
    source = Path(__file__).with_name("candidate.py")
    if not source.is_file():
        print(__doc__)
        print("未作答，尚未执行验收。")
        return 0
    decide = run_path(str(source)).get("decide")
    if not callable(decide):
        print("请在 candidate.py 中定义 decide 函数。")
        return 1

    passed = 0
    for case in CASES:
        try:
            error = check_case(case, decide)
        except (AssertionError, LookupError, OSError, TypeError, ValueError) as exc:
            # 汇总常见的断言、调用与模拟接口错误，其他异常保留完整调试堆栈。
            error = f"{type(exc).__name__}，{exc}"
        print(case.title, f"未通过，{error}" if error else "通过")
        if not error:
            passed += 1
    print(f"模拟验收通过 {passed}/{len(CASES)} 例，只检验受限执行流程。")
    return int(passed != len(CASES))


if __name__ == "__main__":
    raise SystemExit(main())
