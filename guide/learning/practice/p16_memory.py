"""第 16 章。给星桥助手加上会话指代和可撤销的账号偏好。"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from unittest.mock import patch

from p15_core import OWNERS, QUEUE, State, run


def resolve_ticket(message: str, previous: str) -> str:
    """只接受单个工单号或明确的追问，其他情况交给核心澄清。"""
    text = message.strip()
    if text == "再查一次":
        return previous
    if re.fullmatch(r"T[0-9]+", text):
        return text
    return ""


@dataclass
class Memory:
    """按账号和会话隔离指代。练习只处理顺序请求，退出程序后清空。"""

    active: dict[tuple[str, str], str] = field(default_factory=dict)
    preferences: dict[str, bool] = field(default_factory=dict)

    def save_steps(self, user: str, enabled: bool | None) -> None:
        """显式保存是否附工具步骤。None 表示删除这项偏好。"""
        if not user.strip():
            raise ValueError("需要账号")
        if enabled is None:
            self.preferences.pop(user, None)
        elif isinstance(enabled, bool):
            self.preferences[user] = enabled
        else:
            raise TypeError("偏好只能是布尔值或 None")

    def ask(
        self,
        user: str,
        thread: str,
        message: str,
        *,
        show_steps: bool | None = None,
        execute: Callable[[str, str], State] = run,
    ) -> tuple[State, str]:
        """由可信调用端提供身份、会话与执行函数，返回调试状态与可见文本。"""
        if not user.strip() or not thread.strip():
            raise ValueError("需要账号和会话")
        if show_steps is not None and not isinstance(show_steps, bool):
            raise TypeError("本次显示选项只能是布尔值或 None")

        key = (user, thread)
        # 换单失败后不再猜旧对象。只有新一轮成功，才重新写入指代。
        previous = self.active.pop(key, "")
        ticket_id = resolve_ticket(message, previous)
        state = execute(ticket_id, user)
        if state["user"] != user or state["ticket_id"] != ticket_id:
            raise ValueError("执行结果与本轮账号或工单不符")
        answer = state["answer"]
        if state["status"] != "answered":
            return state, answer
        self.active[key] = ticket_id

        if show_steps is None:
            show_steps = self.preferences.get(user, False)
        if show_steps:
            names = [item["action"]["name"] for item in state["events"]]
            answer += "\n步骤　" + " → ".join(names)
        return state, answer


def demo() -> None:
    """对照同一用户的两段对话，验证偏好只影响展示。"""
    memory = Memory()
    memory.save_steps("lin", True)
    first, text = memory.ask("lin", "A", "T17")
    print("首问", text)
    assert first["status"] == "answered" and "步骤　" in text

    # 只在这轮模拟队列恢复，退出 with 后还原练习数据。
    with patch.dict(QUEUE, {"T17": "running"}):
        again, text = memory.ask("lin", "A", "再查一次", show_steps=False)
    print("本次不附步骤", text)
    assert again["ticket_id"] == "T17" and again["status"] == "answered"
    assert "当前暂停" in first["answer"] and "当前运行中" in text
    assert text == again["answer"]

    empty, _ = memory.ask("lin", "B", "再查一次")
    assert empty["status"] == "clarify"
    other, text = memory.ask("lin", "B", "T18")
    print("新会话", empty["status"], "明确对象后", text)
    assert other["status"] == "answered" and "步骤　" in text
    assert memory.active == {("lin", "A"): "T17", ("lin", "B"): "T18"}

    memory.save_steps("lin", False)
    switched, text = memory.ask("lin", "A", "T18")
    assert switched["ticket_id"] == "T18" and text == switched["answer"]
    assert memory.active["lin", "A"] == "T18"
    memory.save_steps("lin", None)
    assert "lin" not in memory.preferences
    print("换单与清除偏好", memory.active, memory.preferences)


def check_boundaries() -> None:
    """验证跨账号隔离、失效的旧编号与换单失败后的行为。"""
    memory = Memory()
    memory.save_steps("lin", True)
    memory.ask("lin", "A", "T17")
    empty, _ = memory.ask("mei", "A", "再查一次")
    assert empty["status"] == "clarify"
    own, text = memory.ask("mei", "A", "T22")
    assert own["status"] == "answered" and text == own["answer"]

    # 上次访问过 T22，追问前工单转给了别人。
    with patch.dict(OWNERS, {"T22": "lin"}):
        denied, _ = memory.ask("mei", "A", "再查一次")
    assert denied["status"] == "denied" and not denied["events"]
    assert ("mei", "A") not in memory.active and memory.active["lin", "A"] == "T17"
    print("同名会话", empty["status"], "失效编号", denied["status"])

    for message, expected in [
        ("T19", "missing"),
        ("T21", "timeout"),
        ("T17 或 T18", "clarify"),
    ]:
        memory.ask("lin", "A", "T17")
        failed, _ = memory.ask("lin", "A", message)
        repeat, _ = memory.ask("lin", "A", "再查一次")
        print(message, failed["status"], "随后再查", repeat["status"])
        assert failed["status"] == expected and repeat["status"] == "clarify"


if __name__ == "__main__":
    demo()
    check_boundaries()
