"""有界追问候选：词法信号只提供上下文，不判定语义歧义或最终所指。"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from zhiju.file_rag.lexical import lexical_text

type ReferenceStatus = Literal["candidate", "missing", "scope_changed", "limited"]

# 礼貌前缀不代表新任务；“请使用 v2”仍可补充正在等待的条件。
_POLITE = re.compile(r"^(?:请问|麻烦问一下|请|please\b)\s*[，,：:]?\s*", re.I)
_TOPIC_SWITCH = re.compile(
    r"^(?:换一?(?:个话题|个问题|件事)|另一个问题|另外一个问题|新问题|"
    r"(?:new|another|different)\s+(?:topic|question)\b|"
    r"(?:on\s+another\s+topic|switch\s+topics?|change\s+topics?|"
    r"let['’]s\s+(?:switch|change)\s+(?:the\s+)?topics?)\b)\s*[，,：:]?\s*",
    re.I,
)

_FOLLOW = re.compile(
    r"^(?:那(?:么)?(?!个知识库)|(?:默认值|默认设置|失败时|超时后)(?:呢|是多少|怎么办)[？?]?$|怎么(?:修改|调整)[？?]?$|还有呢|然后呢|接下来呢|为什么[？?]?$|继续(?:说|讲|解释)?[。？?]?$)|(?:(?<!其)它们?|这个参数|该参数|上述|前面提到的|刚才的|该配置|这个设置)|^(?:what about|how about|and what)\b|\b(?:it|its|they|them|their)\b",
    re.I,
)
_CONTEXT_NOUN = re.compile(
    r"这个版本|该版本|这些操作|上述操作|刚才提到的|如果(?:切回|切换到|回退到)|"
    r"呢[？?。]?$|前者|后者|两者|二者|相比之下|(?<!提)[上前后]一(?:个|轮|条|版|份|项)|"
    r"[这那](?:一|两)?(?:版|份|类|批)|"
    r"\b(?:this|that|these|those)\s+(?:version|setting|parameter|configuration|operation)s?\b",
    re.I,
)
_CORRECTION = re.compile(
    r"^(?:不是|并非|不对|都不是|均不是|我(?:说|问|指)的是|更正|纠正|改成|换成)|"
    r"^(?:no\b|not\b|neither\b|I\s+(?:meant|mean)\b|correction\b|actually\b)",
    re.I,
)
_NEW_QUESTION = re.compile(
    r"是什么|是多少|如何|怎么|为什么|有哪些|是否|"
    r"^(?:解释|介绍|说明|总结|查询|查一下)|"
    r"^(?:explain|describe|summari[sz]e|what|how|why|which|when|where)\b",
    re.I,
)
# 仅识别有版本标记的数值，保留 IP、阈值、错误码及用户明确排除的版本。
_VERSION = re.compile(
    r"(?<!\d)\d{4}\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*日)?)?\s*版本?|"
    r"\bversion\s+v?\d+(?:\.\d+)*(?![A-Za-z0-9_]|\.\d)|"
    r"(?<![A-Za-z0-9_])v\d+(?:\.\d+)*(?![A-Za-z0-9_]|\.\d)|(?<=版本)\s*\d+(?:\.\d+)*|\d+(?:\.\d+)+(?=\s*版本)"
    r"|(?<=切回)\s*\d+(?:\.\d+)*|(?<=切换到)\s*\d+(?:\.\d+)*|(?<=回退到)\s*\d+(?:\.\d+)*",
    re.I,
)
_NEGATED_VERSION = re.compile(
    r"(?:不(?:要|能|得|再)?(?:使用|用|切回|切换到|回退到)?|禁止(?:使用|用)?|排除|除了?|"
    r"\b(?:except|excluding|without|not(?:\s+use)?|don't\s+use|avoid(?:\s+using)?))"
    r"\s*(?:(?:the\s+)?(?:version|版本)\s*)?$",
    re.I,
)
# 省略比较的一方或要求追加对象。完整的“A 和 B 相比”不单凭比较词接续旧任务。
_COMPARE_WITH = re.compile(
    r"^再?(?:和|跟|与|同)[^，。！？,!?]+?(?:相比|对比|比较|对照)|"
    r"(?:和|跟|与|比)(?:原来|原先|之前|刚才|上次|上一[次版轮])|"
    r"^(?:再[把将]|[把将][^，。！？,!?]+?也)|"
    r"^(?:compared (?:with|to)|versus|vs\.?)\s+",
    re.I,
)
_VERSION_PAIR = re.compile(r"[这那]?两(?:个版本|版)|\bboth versions\b", re.I)
_PAIR_FRAGMENT = re.compile(r"^(?:相差|差额|差多少|各自|分别|两者|二者|前者|后者)")
_CHANGE_VERB = r"(?:改为|调整为|换成|改成|改按|切换到|增至|降至)"
_CONDITION_CHANGE = re.compile(
    rf"^(?:如果|若)?(?:把|将)?(?P<subject>[^，。！？,!?]*?){_CHANGE_VERB}\s*(?=\S)"
)
_BARE_AMOUNT = re.compile(r"^(?:按|以|用)\s*(?=\d)")
# 不把日期的年、月单独当作可替换用量。中文单位在断句或后续语法成分前结束。
_QUANTITY = re.compile(
    r"(?<![a-zA-Z\d.-])(?!\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*[日号])"
    r"\d+(?:\.\d+)?\s*([a-zA-Z]+|[%％]|"
    r"[\u4e00-\u9fff]{1,4}?(?=\W|$|[的后前呢算需各要]|(?<!小)时|重新|重算|再算|计算))"
)


def _reference_candidate(question: str) -> bool:
    """礼貌前缀不影响词法匹配；句内指代和形式it同样只标为待判断。"""
    text = _POLITE.sub("", question.strip(), count=1)
    text = _TOPIC_SWITCH.sub("", text, count=1)
    return bool(
        _FOLLOW.search(text) or _CONTEXT_NOUN.search(text) or _CORRECTION.search(text)
    )


def is_topic_switch(question: str) -> bool:
    """识别明确中英新话题前缀，供追问和待选澄清共享同一边界。"""
    text = _POLITE.sub("", question.strip(), count=1)
    return _TOPIC_SWITCH.match(text) is not None


def is_correction(question: str) -> bool:
    """明确否认或改口只请求保留原任务，不据此确认任何实体。"""
    text = _POLITE.sub("", question.strip(), count=1)
    return not is_topic_switch(text) and _CORRECTION.search(text) is not None


def is_new_question(question: str) -> bool:
    """识别显式换题和独立任务；裸目标后的问号本身不表示结束补问。"""
    text = _POLITE.sub("", question.strip(), count=1)
    return is_topic_switch(text) or (
        not _reference_candidate(text) and _NEW_QUESTION.search(text) is not None
    )


def shares_source_topic(question: str, passages: Sequence[str]) -> bool:
    """在每段已授权原文或用户原问内判断关联，不跨来源凑词。"""
    if not passages or is_new_question(question):
        return False
    text = _POLITE.sub("", question.strip(), count=1).rstrip("？?。.")
    clauses = re.split(r"[，,。！？!?；;]", text)
    terms = [
        word
        for word in lexical_text(text).split()
        if len(word) > 1 and not word.isdigit()
    ]
    if len(terms) < 2:
        return False
    lead = lexical_text(clauses[0]).split()
    for passage in passages:
        tokens = set(lexical_text(passage).split())
        if len(tokens.intersection(terms)) < 2:
            continue
        if terms[0] in tokens:
            return True
        # 复句常先补充新条件，再说明要重算的对象。若开头只替换了
        # 主体、其余词项完整复现，不能仅凭共用属性把它当作省略主体。
        if len(clauses) > 1 and not (len(lead) > 2 and tokens.issuperset(lead[1:])):
            return True
    return False


def _task_fragment(question: str, history: Sequence[str], source_topic: bool) -> bool:
    """识别来源关联、主题片段和单独补充的条件。"""
    text = _POLITE.sub("", question.strip(), count=1).rstrip("？?。.")
    if not history or not text or is_topic_switch(question):
        return False
    if question.strip() in {q.strip() for q in history}:
        return False
    # 条件变化可以带长问题。具名条件须来自当前问题链，避免误接同领域的新任务。
    if change := _CONDITION_CHANGE.match(text):
        subject = change["subject"].strip()
        return not subject or any(subject in item for item in history)
    if _COMPARE_WITH.search(text) or _VERSION_PAIR.match(text):
        return True
    # 多条历史只会来自已确认连续的原问链，比较双方可能分轮给出。
    if _PAIR_FRAGMENT.match(text) and (
        len(history) > 1
        or re.search(r"与|和|、|对比|比较|\b(?:and|vs)\b", history[0], re.I)
    ):
        return True
    if marker := _BARE_AMOUNT.match(text):
        if _VERSION.fullmatch(text, marker.end()):
            return True
        # 单独给出新用量时，单位只作关联信号，不判断量纲或换算。
        if amount := _QUANTITY.match(text, marker.end()):
            return any(amount[1] in _QUANTITY.findall(item) for item in history)
    if source_topic or shares_source_topic(text, history):
        return True
    if len(lexical_text(text).split()) > 12:
        return False
    # 条件从句、单独版本可以替换旧条件，未必与原问复用词项。
    if _VERSION.fullmatch(text) or re.fullmatch(
        r"在[^，。！？,!?]{1,16}(?:时|前|后|下)", text
    ):
        return True

    # 只比较疑问词前的主题。中文取相邻双字，英文保留完整词，避免仅因
    # 两个独立对象都问了相同的属性就继承前一轮。
    subject = _NEW_QUESTION.split(text, maxsplit=1)[0]
    terms = lexical_text(subject).split()
    if not terms or len(terms[0]) < 2 or terms[0].isdigit():
        return False
    if len(terms) <= 2 and len(terms[0]) >= 4:
        return any(terms[0] in lexical_text(item).split() for item in history)
    # 连续主题须出现在同一原问中，避免仅因共同前缀或跨轮拼凑而误接。
    return any(subject.casefold() in item.casefold() for item in history)


def _positive_versions(question: str) -> set[str]:
    """同一版本可被多次提及；比较双方按不同的版本号计数。"""
    return {
        re.sub(r"^\D+|\s+", "", match.group())
        for match in _VERSION.finditer(question)
        if not _NEGATED_VERSION.search(question[: match.start()])
    }


def _without_positive_versions(previous: str) -> str:
    """更新版本时保留显式排除条件。"""

    def keep_exclusion(match: re.Match[str]) -> str:
        return (
            match.group() if _NEGATED_VERSION.search(previous[: match.start()]) else ""
        )

    return _VERSION.sub(keep_exclusion, previous)


def _without_old_amount(previous: str, subject: str, unit: str) -> str:
    """具名条件只更新对应值；无名称且有多个同单位数值时保留原文。"""
    matches = [m for m in _QUANTITY.finditer(previous) if m[1] == unit]
    if subject:
        label = re.compile(rf"{re.escape(subject)}\s*(?:为|按|是|{_CHANGE_VERB})?\s*$")
        matches = [m for m in matches if label.search(previous[: m.start()])]
    if len(matches) != 1:
        return previous
    amount = matches[0]
    prefix = previous[: amount.start()]
    if re.search(
        r"(?:不|勿|禁止|至少|至多|超过|低于|高于|上限|下限|[<>≤≥])\s*$", prefix
    ):
        return previous
    return prefix + previous[amount.end() :]


def _retrieval_topics(question: str, context: Sequence[str]) -> list[str]:
    """由近到远收集更新，只从检索背景移除被替换的值，原问留给生成和授权。"""
    topics: list[str] = []
    versions: set[str] = set()
    needed = 1
    changes: list[tuple[str, str]] = []
    for index, item in enumerate((question, *context)):
        text = _POLITE.sub("", item.strip(), count=1)
        topic = item
        # 明确与旧条件对照时，改动前的取值仍是比较的一方。
        compares_previous = _COMPARE_WITH.search(text) is not None
        if len(versions) < needed:
            current = _positive_versions(item)
            if (
                _VERSION_PAIR.search(text)
                or (not current and _PAIR_FRAGMENT.match(text))
                or (current and compares_previous)
            ):
                needed = 2
            versions.update(current)
        else:
            topic = _without_positive_versions(item)
        if index:
            for subject, unit in changes:
                topic = _without_old_amount(topic, subject, unit)
            if lexical_text(topic) and topic not in topics:
                topics.append(topic)

        change = _CONDITION_CHANGE.match(text)
        marker = change or _BARE_AMOUNT.match(text)
        if (
            not compares_previous
            and marker
            and (amount := _QUANTITY.match(text, marker.end()))
            and _QUANTITY.findall(text).count(amount[1]) == 1
        ):
            changes.append((change["subject"].strip() if change else "", amount[1]))
    return topics


@dataclass(frozen=True)
class ResolvedQuestion:
    """query仅为检索补充；candidate也不表示对象或属性已经确认。"""

    query: str
    reference_status: ReferenceStatus | None = None
    reference_history: tuple[str, ...] = ()


def resolve_question(
    question: str,
    history: Sequence[str],
    scope_changed: bool,
    *,
    clarification_history: Sequence[str] | None = None,
    history_is_chain: bool = False,
    source_topic: bool = False,
) -> ResolvedQuestion:
    """收集最近同范围用户原问，最多6条/1200字符；不足时保留原问。

    历史按从近到远传入，由调用方完成权限与连续范围检查；范围变化时即使
    传来了历史也不消费。不完整链或超预算不截取候选，不返回通用澄清。
    """
    continuing = clarification_history is not None and not is_new_question(question)
    if not _reference_candidate(question) and not continuing:
        if (
            scope_changed
            or clarification_history is not None
            or not _task_fragment(
                question, history if history_is_chain else history[:1], source_topic
            )
        ):
            return ResolvedQuestion(question)
    if scope_changed:
        return ResolvedQuestion(question, "scope_changed")
    if is_topic_switch(question):
        return ResolvedQuestion(question, "missing")
    if continuing and clarification_history is not None:
        return _resolved_context(question, clarification_history)
    if history_is_chain:
        return _resolved_context(question, history)
    if not any(item.strip() for item in history[:6]):
        return ResolvedQuestion(question, "missing")
    limited = ResolvedQuestion(question, "limited")
    context: list[str] = []
    for previous in history[:6]:
        context.append(previous)
        if not previous.strip() or len("；".join(context)) > 1200:
            return limited
        # 未标为连续任务的复合提问中，后一句可能指向本轮首问。
        # 只用首问判断是否继续向前追溯，仍保留这轮完整原文。
        first = re.split(r"[？?]", previous, maxsplit=1)[0]
        if not _reference_candidate(first):
            return _resolved_context(question, context)
        if is_topic_switch(previous):
            return limited
    return limited


def _resolved_context(question: str, context: Sequence[str]) -> ResolvedQuestion:
    """只消费完整有界链；空链表示来源缺环或超限，不截取部分条件。"""
    limited = ResolvedQuestion(question, "limited")
    if (
        not context
        or len(context) > 6
        or any(not item.strip() for item in context)
        or len("；".join(context)) > 1200
    ):
        return limited
    topics = _retrieval_topics(question, context)
    prefix = "；".join(reversed(topics))
    query = f"{prefix}\n追问：{question}"
    return (
        ResolvedQuestion(query, "candidate", tuple(context))
        if len(query) <= 4096
        else limited
    )
