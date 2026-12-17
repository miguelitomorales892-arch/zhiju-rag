"""回答可把数值留给本地计算。仅解释有限的数学表达式，不执行模型代码。"""

import ast
import math
import re
from fractions import Fraction

_SLOT = re.compile(r"\{\{=([^{}]+)\}\}")
_SYMBOLS = str.maketrans(
    "×÷−＋－＊／（）％．，０１２３４５６７８９", "*/-+-*/()%.,0123456789"
)
# 仅在 % 后不可能接求余的右操作数时识别百分数。加减号可能属于带符号的除数。
_PERCENT = re.compile(r"(?<![\w.])([0-9]+(?:\.[0-9]+)?)\s*%(?=\s*(?:$|[*/),]))")


def _coverage(
    start: Fraction, end: Fraction, period: Fraction, duration: Fraction
) -> Fraction:
    """每个周期从起点起持续一段时间，返回与查询区间重合的总长度。"""
    if end < start or period <= 0 or not 0 <= duration <= period:
        raise ValueError("时间区间或周期无效")

    def cumulative(t: Fraction) -> Fraction:
        # 以任一周期的开始为零点。差分同时保留首尾残段，不必枚举所有周期。
        periods, remainder = divmod(t, period)
        return periods * duration + min(remainder, duration)

    return cumulative(end) - cumulative(start)


def _number(node: ast.expr, expression: str) -> Fraction:
    match node:
        case ast.Constant():
            literal = ast.get_source_segment(expression, node) or ""
            if re.fullmatch(r"[0-9.]+", literal):
                return Fraction(literal)
        case ast.UnaryOp(op=ast.USub(), operand=operand):
            return -_number(operand, expression)
        case ast.BinOp(left=left, op=op, right=right):
            a, b = _number(left, expression), _number(right, expression)
            if isinstance(op, ast.Add):
                return a + b
            if isinstance(op, ast.Sub):
                return a - b
            if isinstance(op, ast.Mult):
                return a * b
            if isinstance(op, ast.Div):
                return a / b
            # 仅支持正除数，避免把百分数后的减法误算为负除数求余。
            if isinstance(op, ast.Mod) and b > 0:
                return a % b
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]):
            values = [_number(arg, expression) for arg in args]
            if name == "ceil" and len(values) == 1:
                return Fraction(math.ceil(values[0]))
            if name == "floor" and len(values) == 1:
                return Fraction(math.floor(values[0]))
            if name == "coverage" and len(values) == 4:
                return _coverage(*values)
    raise ValueError("不支持的算式")


def render_calculations(answer: str) -> str:
    """仅对回答中显式标记的算式求值。十进制原数按分数处理，取整前不丢精度。"""

    def replace(match: re.Match[str]) -> str:
        expression = match[1].strip().translate(_SYMBOLS)
        if len(expression) > 256:
            raise ValueError("算式过长")
        expression = _PERCENT.sub(r"(\1/100)", expression)
        try:
            value = _number(ast.parse(expression, mode="eval").body, expression)
        except (SyntaxError, ZeroDivisionError) as exc:
            raise ValueError("算式无效") from exc
        return str(value)

    rendered = _SLOT.sub(replace, answer)
    if "{{=" in rendered:
        raise ValueError("算式标记不完整")
    return rendered
