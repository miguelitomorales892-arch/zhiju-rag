"""恢复 Word 编号定义；不支持的格式明确失败，避免悄悄丢失步骤序号。"""

from xml.etree.ElementTree import Element, fromstring

from docx.oxml.numbering import CT_NumPr
from docx.text.paragraph import Paragraph

from zhiju.core.errors import InvalidDocumentError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def value(node: Element, name: str, default: str = "") -> str:
    child = node.find(W + name)
    return child.get(W + "val", default) if child is not None else default


def list_prefix(
    paragraph: Paragraph, numbering: Element, counters: dict[tuple[int, int], int]
) -> str:
    """按 numId 和层级计数，支持十进制、英文字母与项目符号。"""
    properties = paragraph._p.pPr
    definition = properties.numPr if properties is not None else None
    if definition is None and paragraph.style is not None:
        properties = paragraph.style.element.pPr
        definition = properties.numPr if properties is not None else None
    if not isinstance(definition, CT_NumPr):
        return ""
    # python-docx 的动态 XML 描述器缺少静态类型，转标准元素后校验数值。
    element = fromstring(definition.xml)
    identity = int(value(element, "numId", "0"))
    if identity == 0:
        return ""
    level = int(value(element, "ilvl", "0"))
    num = numbering.find(f"{W}num[@{W}numId='{identity}']")
    if num is None:
        raise InvalidDocumentError("DOCX 列表编号定义缺失")
    abstract_id = value(num, "abstractNumId")
    abstract = numbering.find(f"{W}abstractNum[@{W}abstractNumId='{abstract_id}']")
    if abstract is None:
        raise InvalidDocumentError("DOCX 列表编号定义缺失")
    current = abstract.find(f"{W}lvl[@{W}ilvl='{level}']")
    if current is None:
        raise InvalidDocumentError("DOCX 列表层级定义缺失")
    override = num.find(f"{W}lvlOverride[@{W}ilvl='{level}']")
    if override is not None and override.find(W + "lvl") is not None:
        raise InvalidDocumentError("DOCX 自定义列表层级需先转换并复核")
    start = (
        int(value(override, "startOverride", value(current, "start", "1")))
        if override is not None
        else int(value(current, "start", "1"))
    )
    counters[(identity, level)] = counters.get((identity, level), start - 1) + 1
    for key in list(counters):
        if key[0] == identity and key[1] > level:
            del counters[key]
    if value(current, "numFmt") == "bullet":
        return "  " * level + "• "
    label = value(current, "lvlText", f"%{level + 1}.")
    for index in range(level + 1):
        item = abstract.find(f"{W}lvl[@{W}ilvl='{index}']")
        if item is None:
            raise InvalidDocumentError("DOCX 列表层级定义缺失")
        count = counters.get((identity, index), int(value(item, "start", "1")))
        kind = value(item, "numFmt")
        if kind == "decimal":
            marker = str(count)
        elif kind in {"lowerLetter", "upperLetter"} and 1 <= count <= 26:
            marker = chr((97 if kind == "lowerLetter" else 65) + count - 1)
        else:
            raise InvalidDocumentError("DOCX 列表编号格式需先转换并复核")
        label = label.replace(f"%{index + 1}", marker)
    return "  " * level + label + " "
