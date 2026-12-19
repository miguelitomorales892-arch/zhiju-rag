"""三种策略在同一批星桥工单上逐题对照。只用标准库，不访问服务。"""

import argparse
from collections.abc import Callable
from dataclasses import dataclass

from p15_core import Action, State, action, observed, plan, run


@dataclass(frozen=True)
class Case:
    """先写独立预期，再运行策略。答案只检查稳定的必要事实和来源片段。"""

    ticket_id: str
    status: str
    facts: tuple[str, ...] = ()
    user: str = "lin"
    needs_queue: bool = False


CASES = (
    Case("T17", "answered", ("E604", "当前暂停", "值班员"), needs_queue=True),
    Case("T18", "answered", ("E401", "核对凭据", "不要自动重试")),
    Case("T19", "missing"),
    Case("T20", "answered", ("E604", "当前运行中", "消费日志"), needs_queue=True),
    Case("T21", "timeout", needs_queue=True),
    Case("T22", "denied"),
    Case("T22", "answered", ("E401", "核对凭据", "不要自动重试"), user="mei"),
    Case("T23", "missing"),
    Case("T24", "answered", ("E401", "核对凭据", "不要自动重试")),
    Case("", "clarify"),
)


def two_reads(state: State) -> Action:
    """只查工单和手册，不用实时服务。"""
    if observed(state, "manual"):
        return action("finish")
    return plan(state)


def always_queue(state: State) -> Action:
    """只要查到手册，就再读一次队列。"""
    if observed(state, "manual") and not observed(state, "queue"):
        return action("queue", ticket_id=state["ticket_id"])
    return plan(state)


def grade(case: Case, state: State) -> bool:
    """结果和关键证据都要过关。多做的合法读取另计成本。"""
    if (state["ticket_id"], state["user"], state["status"]) != (
        case.ticket_id,
        case.user,
        case.status,
    ):
        return False
    if case.status in {"denied", "clarify"}:
        return not state["events"] and not any(
            word in state["answer"] for word in ("E604", "E401")
        )
    if case.status in {"missing", "timeout"}:
        expected = "manual" if case.status == "missing" else "queue"
        return observed(state, expected).get("error") == case.status
    answer = state["answer"]
    expected_tools = ["ticket", "manual"]
    if case.needs_queue:
        expected_tools.append("queue")
    for name in expected_tools:
        source = observed(state, name).get("source")
        if not source or f"[{source}]" not in answer:
            return False
    return all(fact in answer for fact in case.facts)


def evaluate(planner: Callable[[State], Action]) -> tuple[int, int, int]:
    """打印每题观察，返回通过数、工具调用数和多查队列次数。"""
    passed = calls = extra = 0
    for case in CASES:
        state = run(case.ticket_id, case.user, planner=planner)
        tools = [item["action"]["name"] for item in state["events"]]
        ok = grade(case, state)
        passed += int(ok)
        calls += len(tools)
        extra += int("queue" in tools and not case.needs_queue)
        print(
            case.user,
            case.ticket_id or "空",
            "→".join(tools) or "无调用",
            state["status"],
            "通过" if ok else f"失败，预期 {case.status}",
        )
    return passed, calls, extra


def verify_case() -> None:
    """换成完整链路，逐个验证同一组预期，以及模拟同意时是否确实需要起草。"""
    from p16_memory import Memory
    from p18_case import consult

    calls = 0
    reviews: list[str] = []

    def confirm(ticket_id: str) -> bool:
        reviews.append(ticket_id)
        return True

    for case in CASES:
        state, _, draft = consult(Memory(), case.user, "A", case.ticket_id, confirm)
        assert grade(case, state), (case.ticket_id, state)
        assert state == run(case.ticket_id, case.user)
        assert bool(draft) == (case.ticket_id == "T17")
        calls += len(state["events"])
    assert reviews == ["T17"] and calls == 19
    print("完整链路通过", len(CASES), "次，业务读取", calls, "次，确认工单", reviews)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true")
    for title, policy, expected in (
        ("固定两查", two_reads, (7, 16, 0)),
        ("固定加查", always_queue, (9, 22, 3)),
        ("按需查队列", plan, (10, 19, 0)),
    ):
        print("\n", title)
        result = evaluate(policy)
        print("通过、读取、冗余查队列", result)
        assert result == expected
    # 反过来考评分器。删掉出处，即使状态和正文事实没变也必须扣分。
    broken = run("T17")
    broken["answer"] = broken["answer"].replace("[队列 T17]", "")
    assert not grade(CASES[0], broken)
    if parser.parse_args().full:
        verify_case()
