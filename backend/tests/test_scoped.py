"""确定性范围输出使用真实文本区间，不依赖模型服务。"""

from dataclasses import replace
from uuid import uuid4

import pytest
from markdown_it import MarkdownIt

from zhiju.chat.citations import validate_citations
from zhiju.chat.scoped import ComparisonSource, _render_scope
from zhiju.chat.types import Citation
from zhiju.file_rag.splitting import split_text


def sample(text: str, version: str, eid: str) -> tuple[ComparisonSource, Citation]:
    source = ComparisonSource(
        uuid4(), uuid4(), uuid4(), "设备手册", version, "current", 1
    )
    citation = Citation(
        eid,
        uuid4(),
        source.document_id,
        source.generation_id,
        uuid4(),
        source.knowledge_base_id,
        source.filename,
        text,
        0,
        len(text),
        1,
        len(text.splitlines()),
        [],
        version,
    )
    return source, citation


def test_compare_keeps_disagreement_and_absence_with_their_own_evidence() -> None:
    a, old = sample("格式：JSON\n端口：8000\n匿名：支持\n导出：CSV [E99]", "v1", "E1")
    b, new = sample("格式：JSON\n端口：8001\n匿名：不支持", "v2", "E2")
    status, answer = _render_scope("compare", [a, b], [old, new], "请比较两个版本")
    assert "| 格式 | JSON [E1] | JSON [E2] | 共同项 |" in answer
    assert "| 端口 | 8000 [E1] | 8001 [E2] | 差异" in answer
    assert (
        "| 匿名 | 支持 [E1] | 不支持 [E2] | 冲突" in answer
        and status == "conflicting_evidence"
    )
    assert "| 导出 | CSV ［E99］ [E1] | 未找到说明 [E2] | 说明缺失 |" in answer
    assert validate_citations(answer, [old, new]).invalid_ids == []
    assert "[E99]" not in answer and "v1" in answer and "v2" in answer
    _, focused = _render_scope("compare", [a, b], [old, new], "只比较端口")
    assert "匿名" not in focused and "8001 [E2]" in focused


def test_summary_reconstructs_a_line_split_across_overlapping_blocks() -> None:
    a, first = sample("主题：第一行\n参数：alpha", "v1", "E1")
    rest = replace(
        first,
        id="E2",
        chunk_id=uuid4(),
        text="alpha-beta\n后续：最后一块",
        start_offset=first.end_offset - 5,
        end_offset=first.end_offset + len("-beta\n后续：最后一块"),
    )
    status, answer = _render_scope(
        "summary", [replace(a, chunk_count=2)], [first, rest], "参数是多少"
    )
    assert status == "answered" and "参数 — alpha-beta [E1][E2]" in answer
    assert "第一行" not in answer and "最后一块" not in answer


def test_steps_keep_each_versions_order_and_report_no_documented_steps() -> None:
    a, old = sample("排查步骤\n1. 隔离节点。\n2. 检查端口 [E55]。", "v1", "E1")
    b, new = sample("步骤1：记录日志。\n步骤2：重启。", "v2", "E2")
    c, none = sample("可选产品：\n1. 路由器\n2. 交换机\n3.14 发布", "v3", "E3")
    status, answer = _render_scope(
        "compare", [a, b, c], [old, new, none], "各个版本的排查步骤是什么？"
    )
    assert status == "answered"
    assert (
        answer.index("1. 隔离节点。 [E1]")
        < answer.index("2. 检查端口 ［E55］。 [E1]")
        < answer.index("步骤1：记录日志。 [E2]")
        < answer.index("步骤2：重启。 [E2]")
    )
    assert "未找到明确编号的排查或操作步骤。[E3]" in answer
    assert "交换机" not in answer and "3.14 发布" not in answer
    assert validate_citations(answer, [old, new, none]).invalid_ids == []


def test_markdown_table_aligns_fields_and_preserves_literal_pipe() -> None:
    a, old = sample("| 模式 | 默认值 |\n| -- | :--: |\n| 管道 | a\\|b |", "v1", "E1")
    b, new = sample(
        "| 模式 | 默认值 |\n| -- | :--: |\n| 管道 | b\\|c [打开](https://example.test) <script> [E1] |",
        "v2",
        "E2",
    )
    status, answer = _render_scope("compare", [a, b], [old, new], "比较管道")
    html = MarkdownIt("default").render(answer)
    assert status == "answered" and "<table>" in html and html.count("<td>") == 4
    assert "<td>模式 / 管道</td>" in html and "<td>差异" in html
    assert "默认值：a|b [E1]" in html and "默认值：b|c [打开]" in html
    assert "<a " not in html and "<script>" not in html and "［E1］ [E2]" in html


def test_same_field_in_two_sections_remains_paired_with_its_role() -> None:
    a, old = sample("## 管理端\n超时：30\n## 客户端\n超时：60", "v1", "E1")
    b, new = sample("## 客户端\n超时：30\n## 管理端\n超时：60", "v2", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较超时")
    assert "| 管理端 / 超时 | 30 [E1] | 60 [E2] | 差异" in answer
    assert "| 客户端 / 超时 | 60 [E1] | 30 [E2] | 差异" in answer
    assert "共同项" not in answer
    _, focused = _render_scope("compare", [a, b], [old, new], "只比较管理端的超时")
    assert "管理端 / 超时" in focused and "客户端 / 超时" not in focused


def test_table_label_and_unresolved_duplicate_values_never_form_false_matches() -> None:
    a, old = sample(
        "重试：30\n重试：60\n重试：30\n\n| 管理端 | 值 |\n| -- | -- |\n| 超时 | 80 |",
        "v1",
        "E1",
    )
    b, new = sample(
        "重试：60\n重试：30\n重试：30\n\n| 客户端 | 值 |\n| -- | -- |\n| 超时 | 80 |",
        "v2",
        "E2",
    )
    _, answer = _render_scope("compare", [a, b], [old, new], "比较所有参数")
    assert "共同项" not in answer and "需核对" in answer
    assert (
        "30 [E1]；60 [E1]；30 [E1]" in answer and "60 [E2]；30 [E2]；30 [E2]" in answer
    )
    assert "| 管理端 / 超时 | 值：80 [E1] | 未找到说明 [E2]" in answer
    assert "| 客户端 / 超时 | 未找到说明 [E1] | 值：80 [E2]" in answer


def indexed_sample(
    text: str, version: str, first_id: int
) -> tuple[ComparisonSource, list[Citation]]:
    source, template = sample(text, version, f"E{first_id}")
    chunks = split_text(text, markdown=True)
    return replace(source, chunk_count=len(chunks)), [
        replace(
            template,
            id=f"E{first_id + i}",
            chunk_id=uuid4(),
            text=c.text,
            title_path=list(c.title_path),
            start_offset=c.start_offset,
            end_offset=c.end_offset,
            start_line=c.start_line,
            end_line=c.end_line,
        )
        for i, c in enumerate(chunks)
    ]


def test_prose_comparison_focuses_requested_fields_and_keeps_source_sentences() -> None:
    a, old = sample(
        "# 海岚工具说明\n海岚SDK 3.7默认请求超时为17秒。\n"
        "重试参数名为attempts，默认值为4。\n连接配置使用host字段。",
        "3.7",
        "E1",
    )
    b, new = sample(
        "# 海岚工具说明\n海岚SDK 5.2默认请求超时为43秒。\n"
        "重试参数改名为retry_limit，默认值为1。\n连接配置使用url字段。",
        "5.2",
        "E2",
    )
    status, answer = _render_scope(
        "compare", [a, b], [old, new], "比较海岚SDK 3.7和5.2默认超时与重试设置"
    )
    rows = [line for line in answer.splitlines() if line.startswith("| ")][1:]
    assert status == "answered" and len(rows) == 2
    assert "17秒。 [E1]" in rows[0] and "43秒。 [E2]" in rows[0]
    assert "attempts，默认值为4。 [E1]" in rows[1]
    assert "retry&#95;limit，默认值为1。 [E2]" in rows[1]
    assert "无法唯一配对" not in answer and "连接配置" not in answer
    assert validate_citations(answer, [old, new]).invalid_ids == []


def test_operation_sequence_is_separate_from_field_value_comparison() -> None:
    a, old = sample("# 栖云客户端\n重试参数名为try_budget，默认值为7。", "v4", "E1")
    procedure = "切换时先更新连接与重试配置，然后执行连通性检查。"
    b, new = sample(
        f"# 栖云客户端\n重试参数改名为attempt_limit，默认值为3。\n{procedure}",
        "v5",
        "E2",
    )
    _, answer = _render_scope("compare", [a, b], [old, new], "比较栖云客户端重试默认值")
    row = next(
        line for line in answer.splitlines() if line.startswith("| 栖云客户端 /")
    )
    assert "默认值为7。 [E1]" in row and "默认值为3。 [E2]" in row
    assert "差异" in row and "需核对" not in row
    assert procedure not in row
    assert f"{procedure} [E2]" in answer
    assert validate_citations(answer, [old, new]).invalid_ids == []


@pytest.mark.parametrize(
    "extra_statement",
    [
        "若链路拥塞，重试为9次。",
        "更新时先检查连接，重试为9次，然后执行连通性检查。",
        "若检查通过，先更新重试配置，然后执行连通性检查。",
        "先调整重试到两次，再执行连通性检查。",
        "先修改重试策略，改用线性重试，再执行连通性检查。",
        "网络拥塞时先修改重试参数，再执行健康检查。",
        "不要先修改重试参数，再执行健康检查。",
        "先修改重试参数，再执行重试两遍。",
    ],
)
def test_existing_field_values_do_not_hide_additional_conditions(
    extra_statement: str,
) -> None:
    a, old = sample("# 栖云客户端\n重试参数名为try_budget，默认值为7。", "v4", "E1")
    b, new = sample(
        "# 栖云客户端\n重试参数改名为attempt_limit，默认值为3。\n" + extra_statement,
        "v5",
        "E2",
    )
    _, answer = _render_scope("compare", [a, b], [old, new], "比较栖云客户端重试默认值")
    row = next(
        line for line in answer.splitlines() if line.startswith("| 栖云客户端 /")
    )
    assert f"{extra_statement} [E2]" in row
    assert "需核对" in row and "无法安全对齐" in row


def test_prose_fields_keep_section_roles_and_duplicate_statements() -> None:
    a, old = sample(
        "## 服务端\n默认请求超时为19秒。\n## 客户端\n默认请求超时为71秒。\n"
        "默认请求超时为83秒。",
        "v4",
        "E1",
    )
    b, new = sample(
        "## 客户端\n默认请求超时为83秒。\n默认请求超时为71秒。\n"
        "## 服务端\n默认请求超时为29秒。",
        "v5",
        "E2",
    )
    _, answer = _render_scope("compare", [a, b], [old, new], "比较默认超时")
    server = next(line for line in answer.splitlines() if line.startswith("| 服务端 /"))
    client = next(line for line in answer.splitlines() if line.startswith("| 客户端 /"))
    assert "19秒。 [E1]" in server and "29秒。 [E2]" in server
    assert "71秒。 [E1]；默认请求超时为83秒。 [E1]" in client
    assert "需核对" in client and "共同项" not in answer
    _, focused = _render_scope("compare", [a, b], [old, new], "比较服务端默认超时")
    assert "客户端" not in focused


def test_uncertain_prose_retains_conditions_and_multiple_statements() -> None:
    a, old = sample(
        "# 说明\n若网络拥塞，超时为18秒。\n超时可能为28秒。\n超时为38秒。重试为6次。",
        "v4",
        "E1",
    )
    b, new = sample("# 说明\n超时为48秒。", "v5", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较所有配置")
    for sentence in old.text.splitlines()[1:]:
        assert sentence in answer
    assert "| 超时 |" not in answer
    assert "共同项" not in answer and "需核对" in answer


@pytest.mark.parametrize(
    ("left_text", "right_text"),
    [
        ("管理SDK 3.7默认超时为17秒。", "客户端SDK 5.2默认超时为43秒。"),
        ("海岚SDK 3.70默认超时为17秒。", "海岚SDK 5.20默认超时为43秒。"),
    ],
)
def test_prose_does_not_merge_different_products_or_partial_version_prefixes(
    left_text: str, right_text: str
) -> None:
    a, old = sample(left_text, "3.7", "E1")
    b, new = sample(right_text, "5.2", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较默认超时")
    rows = [line for line in answer.splitlines() if line.startswith("| ")][1:]
    assert len(rows) == 2
    assert all("未找到说明" in row for row in rows)
    assert left_text in answer and right_text in answer


def test_scope_displays_versions_and_state_without_internal_identifiers() -> None:
    a, old = sample("超时：17", "v4", "E1")
    b, new = sample("超时：43", "v5", "E2")
    a = replace(a, state="historical")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较超时")
    assert a.filename in answer and "v4" in answer and "v5" in answer
    assert "历史" in answer and "当前" in answer
    assert str(a.generation_id) not in answer and str(b.generation_id) not in answer
    assert "文本块" not in answer and "chunk" not in answer
    assert "[E1]" in answer and "[E2]" in answer


@pytest.mark.parametrize(
    "old_statement",
    ["若网络拥塞，超时为18秒。", "超时为38秒。重试为6次。"],
)
def test_focused_comparison_keeps_related_unaligned_original(
    old_statement: str,
) -> None:
    a, old = sample(f"## 网络\n{old_statement}", "v4", "E1")
    b, new = sample("## 网络\n超时为48秒。", "v5", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较超时")
    assert f"{old_statement} [E1]" in answer
    assert "未找到说明 [E1]" not in answer
    assert "无法安全对齐" in answer
    assert "共同项" not in answer and "冲突" not in answer


def test_requested_role_excludes_other_role_with_shorter_field_label() -> None:
    a, old = sample("## 管理端\n默认超时为18秒。\n## 客户端\n超时：28秒", "v4", "E1")
    b, new = sample("## 管理端\n默认超时为48秒。\n## 客户端\n超时：58秒", "v5", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "只比较管理端的超时")
    assert "默认超时为18秒。 [E1]" in answer
    assert "默认超时为48秒。 [E2]" in answer
    assert "客户端" not in answer and "28秒" not in answer and "58秒" not in answer


def test_unaligned_related_text_does_not_cross_section_roles() -> None:
    a, old = sample(
        "## 管理端\n若网络拥塞，超时为18秒。\n## 客户端\n若网络拥塞，超时为28秒。",
        "v4",
        "E1",
    )
    b, new = sample("## 管理端\n超时为48秒。\n## 客户端\n超时为58秒。", "v5", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较管理端超时")
    assert "若网络拥塞，超时为18秒。 [E1]" in answer
    assert "客户端" not in answer and "28秒" not in answer and "58秒" not in answer


def test_focused_summary_keeps_unaligned_related_original() -> None:
    a, old = sample("## 网络\n若网络拥塞，超时为18秒。", "v4", "E1")
    b, new = sample("## 网络\n超时为48秒。", "v5", "E2")
    _, answer = _render_scope("summary", [a, b], [old, new], "总结超时")
    assert "若网络拥塞，超时为18秒。 [E1]" in answer
    assert "未找到对应正文说明。[E1]" not in answer
    assert "超时为48秒。 [E2]" in answer


def test_product_context_is_preserved_when_prose_cannot_be_parsed() -> None:
    a, old = sample(
        "# 说明\n海岚SDK 3.7若网络拥塞，超时为18秒。\n"
        "远帆SDK 3.7若网络拥塞，超时为28秒。",
        "3.7",
        "E1",
    )
    b, new = sample("# 说明\n海岚SDK 5.2默认超时为48秒。", "5.2", "E2")
    _, answer = _render_scope("compare", [a, b], [old, new], "比较海岚SDK超时")
    assert "海岚SDK 3.7若网络拥塞，超时为18秒。 [E1]" in answer
    assert "未找到说明 [E1]" not in answer
    assert "无法安全对齐" in answer
    assert "远帆SDK" not in answer and "28秒" not in answer


def test_product_filter_also_applies_when_both_versions_have_only_unknown_prose() -> (
    None
):
    a, old = sample(
        "# 说明\n海岚SDK 3.7若网络拥塞，超时为18秒。\n"
        "远帆SDK 3.7若网络拥塞，超时为28秒。",
        "3.7",
        "E1",
    )
    b, new = sample(
        "# 说明\n海岚SDK 5.2若网络拥塞，超时为48秒。\n"
        "远帆SDK 5.2若网络拥塞，超时为58秒。",
        "5.2",
        "E2",
    )
    _, answer = _render_scope("compare", [a, b], [old, new], "比较海岚SDK超时")
    assert "若网络拥塞，超时为18秒。 [E1]" in answer
    assert "若网络拥塞，超时为48秒。 [E2]" in answer
    assert "远帆SDK" not in answer


@pytest.mark.parametrize(
    ("root_a", "root_b", "sub_a", "sub_b", "aligned"),
    [
        ("设备手册 v1", "设备手册 v2", "网络", "网络", True),
        ("设备手册 v1", "设备手册 2.0", "网络", "网络", True),
        ("设备手册（v1）", "设备手册（v2）", "网络", "网络", True),
        ("管理端 v1", "客户端 v2", "网络", "网络", False),
        ("设备手册 v10", "设备手册 v20", "网络", "网络", False),
        ("型号Modelv1", "型号Modelv2", "网络", "网络", False),
        ("设备手册 v1", "设备手册 v2", "协议 v1", "协议 v2", False),
        ("设备 1", "设备 2", "网络", "网络", False),
    ],
)
def test_indexed_versioned_root_only_aligns_matching_explicit_version(
    root_a: str, root_b: str, sub_a: str, sub_b: str, aligned: bool
) -> None:
    a, left = indexed_sample(f"# {root_a}\n## {sub_a}\n超时：30", "1.0", 1)
    b, right = indexed_sample(f"# {root_b}\n## {sub_b}\n超时：60", "v2", 1 + len(left))
    assert left[-1].title_path == [root_a, sub_a]
    assert right[-1].title_path == [root_b, sub_b]
    _, answer = _render_scope("compare", [a, b], [*left, *right], "比较超时")
    rows = [s for s in answer.splitlines() if s.startswith("| ") and "/ 超时 |" in s]
    if aligned:
        assert len(rows) == 1 and rows[0].startswith("| 设备手册 / 网络 / 超时 |")
        assert "30 [" in rows[0] and "60 [" in rows[0] and "| 差异" in rows[0]
    else:
        assert len(rows) == 2 and all("说明缺失" in row for row in rows)
