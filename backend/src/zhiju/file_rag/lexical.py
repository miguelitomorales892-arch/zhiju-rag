"""确定性技术文本词项；原文与定位不受检索预处理影响。"""

import re

LEXICAL_VERSION = "bm25-cjk2-code-v1"
LEXICAL_FIELD = "lexical_v1"
_PARTS = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+|[A-Za-z0-9_./:\\+#-]+")


def lexical_text(text: str) -> str:
    """中文相邻双字、完整技术标识符及子词；不冒充语言学分词或语义模型。

    中文单字单独出现时保留；多字正文不展开全部单字，单字查询召回有限。
    ASCII 大小写不敏感；路径、版本、错误码完整词项避免丢失关键符号。
    """
    tokens: list[str] = []
    for part in _PARTS.findall(text):
        if "\u3400" <= part[0] <= "\u9fff":
            tokens.extend(
                [part]
                if len(part) == 1
                else [part[index : index + 2] for index in range(len(part) - 1)]
            )
        else:
            token = part.strip(".:").lower()
            if not any(character.isalnum() for character in token):
                continue
            tokens.append(token)
            pieces = re.findall("[a-z0-9]+", token)
            if len(pieces) > 1:
                tokens.extend(pieces)
    return " ".join(tokens)
