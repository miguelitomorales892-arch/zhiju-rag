"""短答算式只做确定的数值运算，与具体问题和资料无关。"""

import pytest

from zhiju.chat.calculations import render_calculations


@pytest.mark.parametrize(
    ("expression", "result"),
    [
        ("ceil(0.1 * 30)", "3"),
        ("(11*3+2)%6", "5"),
        ("floor((9 - 1) × 3 ÷ 5)", "4"),
        ("1/3 + 1/3 + 1/3", "1"),
        ("250 × 12.4%", "31"),
        ("（１－２５％）＊６０", "45"),
        ("90 / 75%", "120"),
        ("ceil(35% * 12)", "5"),
        ("coverage(2, 23, 10, 4)", "9"),
        ("coverage(5, 10, 10, 4)", "0"),
        ("coverage(-1, 2, 8, 5)", "2"),
        ("coverage(1, 3, 6, 4)", "2"),
        ("coverage(0, 25, 5, 5)", "25"),
    ],
)
def test_exact_arithmetic_and_periodic_intersection(
    expression: str, result: str
) -> None:
    assert render_calculations("{{=" + expression + "}}") == result


def test_substitutions_leave_normal_markdown_and_templates_alone() -> None:
    answer = "参数 {{name}}，{{=ceil(17/5)}} 组，余量 {{=4*5-17}} [E2]。"
    assert render_calculations(answer) == "参数 {{name}}，4 组，余量 3 [E2]。"


@pytest.mark.parametrize(
    "expr",
    [
        "2**9",
        "f(1)",
        "1/0",
        "1%0",
        "300*20%-10",
        "10％－2",
        "25%%",
        "1+",
        "coverage(2,1,3,1)",
        "",
        "{{=3}}",
    ],
)
def test_unsupported_calculations_do_not_produce_numbers(expr: str) -> None:
    with pytest.raises(ValueError):
        render_calculations("{{=" + expr + "}}")
