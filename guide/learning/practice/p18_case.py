"""星桥工单排障助手。直接运行回放一组会话，参数 --chat 进入离线互动。"""

import argparse
from collections.abc import Callable, Hashable
from typing import NotRequired
from unittest.mock import patch
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from langsmith import tracing_context
from p15_core import QUEUE, State, start
from p16_memory import Memory
from p17_langchain import run_turn
from p18_graph import Flow, draft_note, review, route


class Session(Flow):
    """一次排障的私有消息历史，不跨用户话轮复用。"""

    messages: NotRequired[list[BaseMessage]]


def build_case(
    model: BaseChatModel | None = None,
) -> CompiledStateGraph[Session, None, Session, Session]:
    """把规划和调用配对为一个图节点。默认使用内存模拟响应。"""

    def turn(state: Session) -> dict[str, State | list[BaseMessage]]:
        task, messages = run_turn(state["task"], state.get("messages"), model=model)
        # run_turn 返回整份消息列表，覆盖旧字段，避免用追加规则重复累加。
        return {"task": task, "messages": messages}

    graph = StateGraph(Session)
    graph.add_node("turn", turn)
    graph.add_node("review", review)
    graph.add_node("draft", draft_note)
    paths: dict[Hashable, str] = {"more": "turn", "ask": "review", "stop": END}
    graph.add_conditional_edges(START, route, paths)
    graph.add_conditional_edges("turn", route, paths)
    graph.add_conditional_edges(
        "review", lambda s: s["approved"], {True: "draft", False: END}
    )
    graph.add_edge("draft", END)
    return graph.compile(checkpointer=InMemorySaver())


def consult(
    memory: Memory,
    user: str,
    thread: str,
    message: str,
    confirm: Callable[[str], bool],
    *,
    model: BaseChatModel | None = None,
) -> tuple[State, str, str]:
    """执行一次请求。只有私有的 task 供测试用，界面只展示答复和已确认的草稿。"""
    draft = ""

    def execute(ticket_id: str, owner: str) -> State:
        nonlocal draft
        # 练习版一次请求持有一张图。业务会话可以有多次请求，每次用新的检查点。
        graph = build_case(model)
        config: RunnableConfig = {"configurable": {"thread_id": uuid4().hex}}
        result = graph.invoke({"task": start(ticket_id, owner)}, config, version="v2")
        if result.interrupts:
            approved = confirm(ticket_id)
            result = graph.invoke(Command(resume=approved), config, version="v2")
        if result.interrupts:
            raise RuntimeError("本练习每次排障最多确认一次")
        draft = result.value.get("draft", "")
        return result.value["task"]

    with tracing_context(enabled=False):
        state, answer = memory.ask(user, thread, message, execute=execute)
    return state, answer, draft


def demo() -> None:
    """同一会话追问重新取证。另开会话、超时、拒绝和确认期间撤权分别验证。"""
    from p15_core import OWNERS

    memory = Memory()
    memory.save_steps("lin", True)
    requests: list[str] = []

    def agree(ticket_id: str) -> bool:
        requests.append(ticket_id)
        return True

    initial, text, draft = consult(memory, "lin", "A", "T17", agree)
    print("首问", text, draft, sep="\n")
    assert initial["status"] == "answered" and draft and "当前暂停" in draft
    with patch.dict(QUEUE, {"T17": "running"}):
        latest, text, draft = consult(memory, "lin", "A", "再查一次", agree)
        print("追问", text, sep="\n")
        assert "当前运行中" in latest["answer"] and not draft
    for name, query, expected in [
        ("B", "再查一次", "clarify"),
        ("A", "T18", "answered"),
        ("A", "T19", "missing"),
        ("A", "T21", "timeout"),
        ("A", "T22", "denied"),
    ]:
        state, text, draft = consult(memory, "lin", name, query, agree)
        print(name, query, state["status"], text)
        assert state["status"] == expected and not draft
    assert requests == ["T17"]
    assert not consult(memory, "lin", "A", "T17", lambda _: False)[2]

    def revoke(ticket_id: str) -> bool:
        OWNERS[ticket_id] = "mei"
        return True

    with patch.dict(OWNERS):
        denied, text, draft = consult(memory, "lin", "A", "T17", revoke)
        assert denied["status"] == "denied" and not draft and "E604" not in text


def chat() -> None:
    """在 PyCharm 的 Run 窗口交互。固定模拟账号，不访问真实工单。"""
    memory = Memory()
    memory.save_steps("lin", True)

    def confirm(ticket_id: str) -> bool:
        return (
            input(f"{ticket_id} 队列暂停，生成本地交接草稿？输入“同意”确认　").strip()
            == "同意"
        )

    print("可输入 T17、T18、T19、T20、T21、T22、再查一次、退出")
    while (message := input("工单号或追问　").strip()) != "退出":
        _, text, draft = consult(memory, "lin", "A", message, confirm)
        print(text)
        if draft:
            print("草稿（未发送）", draft)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat", action="store_true")
    if parser.parse_args().chat:
        chat()
    else:
        demo()
