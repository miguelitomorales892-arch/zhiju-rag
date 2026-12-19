"""第 7 章。仅运行改写、澄清和记忆的纯函数，不创建真实对话。"""

from zhiju.chat.clarification import QuestionContext, resolve_selection
from zhiju.chat.followups import resolve_question
from zhiju.chat.memory_policy import auto_content, relevant_memories

QUESTION = "那遇到 HTTP 503 呢？"
OPTIONS = ["星桥网关", "Nova SDK"]
MEMORY_QUESTION = "如何在 Windows 上安装？"


def compare_scopes() -> None:
    """同一句话分别遇到可用历史、范围变化、无历史。"""
    previous = ["星桥网关返回 HTTP 401，能自动重试吗？"]
    cases: list[tuple[list[str], bool]] = [
        (previous, False),
        (previous, True),
        ([], False),
    ]
    for history, changed in cases:
        result = resolve_question(QUESTION, history, changed)
        print(result.reference_status, repr(result.query), result.reference_history)


def inspect_choices() -> None:
    """区分选中候选、保留补问、切换话题，再看记忆写入意愿。"""
    target = QuestionContext(
        question="重试几次？", attribute="重试上限", options=OPTIONS
    )
    for reply in ["第二个", "第四个", "如何安装？"]:
        choice = resolve_selection(reply, target)
        print(reply, "新问题" if choice is None else choice.selected)
    for message in [
        "我通常使用 Windows。如何安装？",
        "我通常使用 Windows，但这条不要保存",
    ]:
        print(auto_content(message))


def inspect_recalculation() -> None:
    """查询清理旧运量，历史仍保留旧运量供核对。"""
    history = [
        "把运量改为 75 吨。",
        "与 v2.1 相比，每批差额多少？",
        "青线 v1.2 运量为 40 吨，运距 12 公里，费用多少？",
    ]
    result = resolve_question(
        "按 90 吨重新算一次。", history, False, history_is_chain=True
    )
    print(result.query)
    print(result.reference_history)
    assert "40 吨" not in result.query and "75 吨" not in result.query
    assert result.reference_history == tuple(history)


def rank_preferences() -> None:
    """比较技术问题与直接询问个人记忆时的排序。"""
    memories = ["我偏好中文", "我通常使用 Linux", "我通常使用 Windows"]
    relevant = relevant_memories(MEMORY_QUESTION, memories)
    recalled = relevant_memories("我之前让你记住了什么？", memories)
    print(relevant)
    print(recalled)


if __name__ == "__main__":
    print("A 历史范围")
    compare_scopes()
    print("B 选择与保存意愿")
    inspect_choices()
    print("C 运量变化")
    inspect_recalculation()
    print("D 记忆排序")
    rank_preferences()
