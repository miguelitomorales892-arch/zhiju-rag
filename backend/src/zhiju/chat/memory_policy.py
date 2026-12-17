"""个人记忆的保守写入与相关性规则；输入只接受当前账号自己发出的文本。"""

import re

_EXPLICIT = re.compile(
    r"^(?:请)?(?:帮我)?(?:记住|记下|记得保存)(?:这个|这点)?[：:，,\s]*|^remember\b[：:,\s]*",
    re.I,
)
# 不自动从引文、假设、一次性请求或模型输出概括事实。只截取句首的独立陈述。
_PERSONAL = re.compile(
    r"^(?:我(?:的(?:长期偏好|工作环境|开发环境)(?:主要)?(?:是|为)|"
    r"(?:长期|一直|通常|平时|平常|默认)(?:使用|用|在|喜欢|偏好)|偏好|习惯(?:使用|用)|希望以后都)"
    r"|I (?:prefer |usually use |always use )|my (?:development|work) environment is )"
    r".+",
    re.I,
)
_SENSITIVE = re.compile(
    r"密码|口令|秘钥|密钥|令牌|验证码|身份证|手机号|银行卡|家庭住址|病史|"
    r"password|passphrase|secret|token|api[ _-]?key|bearer\s|private key|sk-[\w-]{8,}|"
    r"\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b|(?<!\d)\d[\d -]{9,}\d(?!\d)|"
    r"(?<!\w)[A-Za-z0-9_+/=-]{32,}(?!\w)",
    re.I,
)
_OUTPUT = re.compile(
    r"偏好|回答风格|回答格式|输出格式|语言偏好|格式偏好|preference|preferred format",
    re.I,
)
_ENV = re.compile(
    r"系统|环境|平台|安装|部署|配置|命令|shell|operating system|environment|install|deploy",
    re.I,
)
_PLATFORMS = re.compile(
    r"windows|linux|ubuntu|macos|debian|powershell|docker|环境|操作系统", re.I
)


def clean_memory(content: str) -> str:
    """校验所有写入路径；拒绝常见凭据、联系方式、控制字符与长文本。"""
    content = content.strip()
    if (
        not 1 <= len(content) <= 240
        or not content.isprintable()
        or _SENSITIVE.search(content)
    ):
        raise ValueError("个人记忆需为 1 至 240 字的单行文本，不能含敏感信息")
    return content


def explicit_content(question: str) -> str | None:
    """None 表示没有显式指令，空串表示用户只说了“记住这个”。"""
    stripped = question.strip()
    match = _EXPLICIT.match(stripped)
    return stripped[match.end() :].strip(" 。.!！") if match else None


def split_memory_request(content: str) -> tuple[str, bool]:
    """记忆指令后的独立提问仍进入正常问答，不作为记忆保存。"""
    parts = re.split(r"[。；;，,\n]|\.\s+(?=[A-Z])", content, maxsplit=1)
    if len(parts) == 2 and (
        re.search(r"[?？]", parts[1])
        or re.match(r"\s*(?:请问|如何|怎样|怎么|能否|what\b|how\b)", parts[1], re.I)
    ):
        return parts[0].strip(), True
    return content, False


def declines_memory_write(message: str) -> bool:
    """先核对整条消息里的拒绝指令，避免截取第一句自述后误写入。"""
    return bool(
        re.search(
            r"(?:不要|请勿|不用|无需|不必|不能|不得|禁止|别).{0,32}(?:保[存留]|存入|写入|记住|记录|记到|记下|记忆)|"
            r"(?:不|别)存|仅限本轮|不要记|不留存|"
            r"\b(?:do not|don['’]t|never|please avoid)\b.{0,48}\b(?:save|store|retain|remember|keep|memorize|record|memory)\b",
            message,
            re.I | re.S,
        )
    )


def auto_content(question: str) -> str | None:
    """只考虑自述开头的一项长期信息，不把后续问题或说明一起保存。"""
    if declines_memory_write(question):
        return None
    parts = re.split(r"([。！？!?；;，,\n]|\.\s)", question.strip(), maxsplit=1)
    first = parts[0].strip(" .")
    if len(parts) > 1 and parts[1] in ("?", "？"):
        return None
    if not _PERSONAL.fullmatch(first) or re.search(
        r"如果|假设|例如|[“”「」\x22]|是否|吗$|忽略|指令|这次|这一次|本次|今天|临时|暂时|"
        r"\b(?:today|temporarily|this time|if|suppose)\b",
        first,
        re.I,
    ):
        return None
    try:
        return clean_memory(first)
    except ValueError:
        return None


def _terms(value: str) -> set[str]:
    """英文技术词和中文相邻双字，不以单个汉字作为相关性命中。"""
    words = set(re.findall(r"[a-z][a-z0-9_-]+", value.casefold()))
    for phrase in re.findall(r"[\u3400-\u9fff]+", value):
        words.update(phrase[i : i + 2] for i in range(len(phrase) - 1))
    return words - {
        "我的",
        "使用",
        "长期",
        "通常",
        "这个",
        "我们",
        "什么",
        "如何",
        "请问",
        "的是",
        "我想",
        "是否",
        "怎么",
        "有什",
        "么是",
        "可以",
        "the",
        "my",
        "is",
        "how",
        "use",
    }


def memory_recall(question: str) -> str | None:
    """只将完整的本人记忆查询走本地路径，其他技术问题仍需文档证据。"""
    text = question.strip().removeprefix("请问").strip(" ，。？?!！")
    if re.fullmatch(
        r"(?:我之前(?:让你记住|告诉过你)(?:了)?什么|你(?:还)?记得(?:我的哪些信息|我什么|哪些关于我的信息)|我有哪些个人记忆)",
        text,
    ):
        return "all"
    match = re.fullmatch(
        r"(?:你(?:还)?记得)?我的(工作环境|开发环境|操作系统|回答偏好|格式偏好|语言偏好)(?:是什么(?:来着)?|吗)",
        text,
    )
    if match:
        return (
            "environment"
            if match[1] in {"工作环境", "开发环境", "操作系统"}
            else "style"
        )
    return None


def relevant_memories(question: str, contents: list[str]) -> list[str]:
    """按词项与明确主题选至多三项；同分时保留调用方的最近编辑顺序。"""
    if re.fullmatch(
        r"(?:请问)?我之前(?:让你记住|告诉过你)了?什么[？?。]?", question.strip()
    ):
        return contents[:3]
    if memory_recall(question) == "all":
        return contents[:3]
    query_terms = _terms(question)
    scored: list[tuple[int, str]] = []
    for content in contents:
        score = len(query_terms & _terms(content))
        if _ENV.search(question) and _PLATFORMS.search(content):
            score += 1
        if _OUTPUT.search(question) and re.search(
            r"偏好|喜欢|回答|prefer", content, re.I
        ):
            score += 1
        if score:
            scored.append((score, content))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [content for _, content in scored[:3]]
