"""星桥排障助手。只读、可重复的工具环境与执行器，先用规则做规划。"""

from collections.abc import Callable
from typing import TypedDict


class Action(TypedDict):
    name: str
    args: dict[str, str]


class Event(TypedDict):
    action: Action
    observation: dict[str, str]


class State(TypedDict):
    user: str
    ticket_id: str
    events: list[Event]
    status: str
    answer: str


# 三个独立的数据源。拥有者来自业务系统，不能由规划器传入。
OWNERS = dict.fromkeys(("T17", "T18", "T19", "T20", "T21", "T23", "T24"), "lin")
OWNERS["T22"] = "mei"
CODES = {
    "T17": "E604",
    "T18": "E401",
    "T19": "E999",
    "T20": "E604",
    "T21": "E604",
    "T22": "E401",
    "T23": "E6040",
    "T24": "E401",
}
MANUAL = {
    "E604": ("queue", "先核对队列，暂停时请值班员确认是否恢复，运行中则核对消费日志。"),
    "E401": ("none", "请核对凭据是否过期，不要自动重试。"),
}
QUEUE = {
    "T17": "paused",
    "T18": "running",
    "T20": "running",
    "T21": "timeout",
    "T22": "running",
    "T24": "timeout",
}
MAX_TOOLS = 3


def action(name: str, **args: str) -> Action:
    return {"name": name, "args": args}


def stop(state: State, status: str, answer: str) -> State:
    return {**state, "status": status, "answer": answer}


def start(ticket_id: str, user: str = "lin") -> State:
    """调用方传入已认证的用户。空编号需要澄清，未知和无权的编号统一拒绝。"""
    state: State = {
        "ticket_id": ticket_id,
        "user": user,
        "events": [],
        "status": "running",
        "answer": "",
    }
    if not ticket_id.strip():
        return stop(state, "clarify", "请提供工单号。")
    if not user or OWNERS.get(ticket_id) != user:
        return stop(state, "denied", "无法访问该工单。")
    return state


def observed(state: State, name: str) -> dict[str, str]:
    """每种工具至多执行一次。没有观察时返回空字典。"""
    for event in state["events"]:
        if event["action"]["name"] == name:
            return event["observation"]
    return {}


def plan(state: State) -> Action:
    """只从已经返回的观察决定下一步，不偷看模拟数据库。"""
    ticket = observed(state, "ticket")
    manual = observed(state, "manual")
    if not ticket:
        return action("ticket", ticket_id=state["ticket_id"])
    if not manual:
        return action("manual", code=ticket["code"])
    if manual["need"] == "queue" and not observed(state, "queue"):
        return action("queue", ticket_id=state["ticket_id"])
    return action("finish")


def read_tool(name: str, ticket_id: str, code: str) -> dict[str, str]:
    """模拟后端，只有 step 核对过参数和授权后才调用。"""
    if name == "ticket":
        return {"code": CODES[ticket_id], "source": f"工单 {ticket_id}"}
    if name == "manual":
        if code not in MANUAL:
            return {"error": "missing"}
        need, rule = MANUAL[code]
        return {"need": need, "rule": rule, "source": f"手册 {code}"}
    if name == "queue":
        value = QUEUE.get(ticket_id, "timeout")
        if value == "timeout":
            raise TimeoutError("模拟队列服务超时")
        return {"state": value, "source": f"队列 {ticket_id}"}
    raise ValueError("未注册的工具")


def finish(state: State) -> State:
    """证据未齐不交付结论。答案只引用当前工单确实取得的材料。"""
    ticket = observed(state, "ticket")
    manual = observed(state, "manual")
    queue = observed(state, "queue")
    if not ticket or not manual:
        return stop(state, "missing", "还没有可核对的工单与手册。")
    summary = (
        f"[{ticket['source']}] {ticket['code']}。[{manual['source']}] {manual['rule']}"
    )
    if manual["need"] == "queue":
        if not queue:
            return stop(state, "missing", "规则要求核对队列，尚无状态。")
        if queue["state"] == "paused":
            advice = "当前暂停，请值班员确认是否恢复。"
        elif queue["state"] == "running":
            advice = "当前运行中，请核对消费日志。"
        else:
            return stop(state, "missing", "队列状态无法识别。")
        summary += f"[{queue['source']}] {advice}"
    return stop(state, "answered", summary)


def step(state: State, proposed: Action, *, limit: int = MAX_TOOLS) -> State:
    """只执行允许的提议。失败的工具调用也记入轨迹，finish 不占读工具名额。"""
    if state["status"] != "running":
        return state
    ticket_id = state["ticket_id"]
    if OWNERS.get(ticket_id) != state["user"]:
        return stop({**state, "events": []}, "denied", "无法访问该工单。")
    if set(proposed) != {"name", "args"}:
        return stop(state, "invalid", "动作字段不正确。")
    name, args = proposed["name"], proposed["args"]
    if name == "finish" and args == {}:
        return finish(state)
    code = observed(state, "ticket").get("code", "")
    # 即使模型编出了参数，也不能切换工单或查询尚未观察到的错误码。
    if name == "manual" and code:
        expected = {"code": code}
    elif name == "ticket" or (name == "queue" and code):
        expected = {"ticket_id": ticket_id}
    else:
        return stop(state, "invalid", "未知动作或缺少前置证据。")
    if args != expected:
        return stop(state, "invalid", "动作参数与当前任务不符。")
    if observed(state, name):
        return stop(state, "repeat", "相同动作已经完成。")
    if len(state["events"]) >= min(limit, MAX_TOOLS):
        return stop(state, "limit", "已用完工具额度。")

    try:
        result = read_tool(name, ticket_id, code)
    except TimeoutError:
        result = {"error": "timeout"}
    if OWNERS.get(ticket_id) != state["user"]:
        return stop({**state, "events": []}, "denied", "无法访问该工单。")
    event: Event = {"action": action(name, **expected), "observation": result}
    updated: State = {**state, "events": [*state["events"], event]}
    if result.get("error") == "timeout":
        return stop(updated, "timeout", "查询超时，未核实队列状态。")
    if result.get("error") == "missing":
        return stop(updated, "missing", "手册未收录该错误码。")
    return updated


def run(
    ticket_id: str,
    user: str = "lin",
    *,
    planner: Callable[[State], Action] = plan,
    limit: int = MAX_TOOLS,
) -> State:
    """每次执行一步再重新判断。模型适配器只能返回建议，不能直接改业务状态。"""
    state = start(ticket_id, user)
    while state["status"] == "running":
        state = step(state, planner(state), limit=limit)
    return state


if __name__ == "__main__":
    for number in ("T17", "T18", "T19", "T20", "T21", "T22", "T23", ""):
        case = run(number)
        print(number or "空编号", case["status"], case["answer"])
        for item in case["events"]:
            print("  ", item["action"], "→", item["observation"])
    assert "当前暂停" in run("T17")["answer"]
    assert "当前运行中" in run("T20")["answer"]
    assert run("T17", limit=2)["status"] == "limit"
    assert run("T18", limit=2)["status"] == "answered"
    assert run("T21")["status"] == "timeout"
    assert run("T23")["status"] == "missing"
    assert run("T22")["events"] == []
    assert run("T22", "mei")["status"] == "answered"
    initial = start("T17")
    once = step(initial, plan(initial))
    assert step(once, plan(initial))["status"] == "repeat"
    assert step(once, action("manual", code="E6040"))["status"] == "invalid"
    assert step(once, action("finish"))["status"] == "missing"
    assert step(initial, action("ticket", ticket_id="T18"))["status"] == "invalid"
    assert not initial["events"]
