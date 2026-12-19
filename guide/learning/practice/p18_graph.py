"""第 18 章。用真实 LangGraph 暂停和恢复星桥工单，草稿只留在内存。"""

from collections.abc import Callable, Hashable
from typing import Literal, NotRequired, TypedDict
from unittest.mock import patch

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from langsmith import tracing_context
from p15_core import OWNERS, Action, State, observed, plan, run, start, step


class Flow(TypedDict):
    """新任务只传 task。每个新任务独占一个 thread_id。"""

    task: State
    proposal: NotRequired[Action]
    approved: NotRequired[bool]
    draft: NotRequired[str]


def route(state: Flow) -> Literal["more", "ask", "stop"]:
    """诊断完成后，只有确实观察到队列暂停才需要准备交接。"""
    task = state["task"]
    if task["status"] == "running":
        return "more"
    if (
        task["status"] == "answered"
        and observed(task, "queue").get("state") == "paused"
    ):
        return "ask"
    return "stop"


def review(state: Flow) -> dict[str, bool | State]:
    """恢复时本节点从头执行。只接受布尔值 True，不把字符串当同意。"""
    task = state["task"]
    choice = interrupt({"ticket_id": task["ticket_id"], "question": "生成交接草稿吗？"})
    # 已确认的是准备草稿的意愿。等待期间工单所属人可能变化，重新检查访问权。
    access = start(task["ticket_id"], task["user"])
    if access["status"] != "running":
        return {"approved": False, "task": access}
    return {"approved": choice is True}


def draft_note(state: Flow) -> dict[str, str]:
    """只组装文字，不发消息、不修改工单。"""
    task = state["task"]
    return {"draft": f"交接 {task['ticket_id']}｜{task['answer']}"}


def build_graph(
    planner: Callable[[State], Action] = plan,
) -> CompiledStateGraph[Flow, None, Flow, Flow]:
    """编译一张图。内存检查点用于同一进程内的教学演示。"""

    def choose(state: Flow) -> dict[str, Action]:
        return {"proposal": planner(state["task"])}

    def execute(state: Flow) -> dict[str, State]:
        return {"task": step(state["task"], state["proposal"])}

    graph = StateGraph(Flow)
    graph.add_node("choose", choose)
    graph.add_node("execute", execute)
    graph.add_node("review", review)
    graph.add_node("draft_note", draft_note)

    # 新任务可能一开始就没有访问权限。入口与每步执行后共用同一条路由规则。
    paths: dict[Hashable, str] = {"more": "choose", "ask": "review", "stop": END}
    graph.add_conditional_edges(START, route, paths)
    graph.add_edge("choose", "execute")
    graph.add_conditional_edges("execute", route, paths)
    graph.add_conditional_edges(
        "review", lambda flow: flow["approved"], {True: "draft_note", False: END}
    )
    graph.add_edge("draft_note", END)
    return graph.compile(checkpointer=InMemorySaver())


def demo() -> None:
    """让三个线程分别经历同意、拒绝和等待期间撤权。"""
    choices: list[str] = []

    def record_plan(task: State) -> Action:
        proposal = plan(task)
        choices.append(proposal["name"])
        return proposal

    graph = build_graph(record_plan)
    a: RunnableConfig = {"configurable": {"thread_id": "a"}}
    b: RunnableConfig = {"configurable": {"thread_id": "b"}}
    c: RunnableConfig = {"configurable": {"thread_id": "c"}}
    baseline = run("T17")
    for config in (a, b, c):
        paused = graph.invoke({"task": start("T17")}, config, version="v2")
        assert paused.value["task"] == baseline
        assert len(paused.interrupts) == 1 and "draft" not in paused.value
        print("等待", paused.interrupts[0].value, graph.get_state(config).next)

    yes = graph.invoke(Command(resume=True), a, version="v2")
    assert not yes.interrupts and yes.value["draft"].startswith("交接 T17")
    assert yes.value["task"] == baseline
    assert not graph.get_state(a).next and graph.get_state(b).next == ("review",)
    print("A", yes.value["draft"])

    no = graph.invoke(Command(resume=False), b, version="v2")
    assert not no.interrupts and not no.value["approved"] and "draft" not in no.value
    print("B 拒绝，保留诊断", no.value["task"]["status"])

    with patch.dict(OWNERS, {"T17": "mei"}):
        revoked = graph.invoke(Command(resume=True), c, version="v2")
        assert revoked.value["task"] == start("T17")
        assert "draft" not in revoked.value and not revoked.value["approved"]
        print("C 等待期间撤权", revoked.value["task"]["status"])

    # 比对调用记录，防止重跑一整轮后碰巧输出完全一样的诊断。
    assert choices == ["ticket", "manual", "queue", "finish"] * 3
    print("三次排障合计规划", len(choices), "次")

    for ticket_id, user, expected in [
        ("T18", "lin", "answered"),
        ("T19", "lin", "missing"),
        ("T20", "lin", "answered"),
        ("T21", "lin", "timeout"),
        ("T17", "other", "denied"),
    ]:
        config = {"configurable": {"thread_id": f"{user}-{ticket_id}"}}
        result = graph.invoke({"task": start(ticket_id, user)}, config, version="v2")
        assert not result.interrupts and "draft" not in result.value
        assert result.value["task"] == run(ticket_id, user)
        assert result.value["task"]["status"] == expected
        print(ticket_id, user, expected)


if __name__ == "__main__":
    with tracing_context(enabled=False):
        demo()
