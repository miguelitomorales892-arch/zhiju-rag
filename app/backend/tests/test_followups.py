"""词法只收集可能相关的历史，不替用户决定指代对象或拒绝自然回答。"""

import pytest

from zhiju.chat.followups import resolve_question, shares_source_topic


@pytest.mark.parametrize(
    "question",
    [
        "处理批次的服务，它自己的超时是多少？",
        "它自己的超时是多少？我指的是处理批次的服务。",
        "When the coordinator starts, what is its retry limit?",
        "What is its retry limit, for the coordinator that starts the workers?",
        "Is it safe to restart the coordinator during deployment?",
        "It is possible to disable logging: how is that configured?",
        "请问，它默认是多少？",
        "Could you tell me its default value?",
        "请问，默认值是多少？",
        "Please, what about the default?",
        "这个版本的监听端口呢？",
        "这些操作后仍然失败，下一步呢？",
        "谁有权执行刚才提到的发布？",
    ],
)
def test_reference_signals_without_history_are_metadata_not_rejections(
    question: str,
) -> None:
    result = resolve_question(question, [], False)
    assert result.query == question
    assert result.reference_status == "missing"
    assert result.reference_history == ()


@pytest.mark.parametrize("scope_changed", [False, True])
@pytest.mark.parametrize(
    "question",
    [
        "数据库的连接数在哪里配置？",
        "How is the coordinator retry limit configured?",
        "其他数据库的参数在哪里配置？",
        "请问代理服务的监听端口是什么？",
    ],
)
def test_independent_questions_ignore_history_and_scope_metadata(
    question: str, scope_changed: bool
) -> None:
    result = resolve_question(question, ["旧主题秘密内容"], scope_changed)
    assert result.query == question and result.reference_status is None
    assert result.reference_history == ()


@pytest.mark.parametrize("history", [[], ["旧主题秘密内容"], ["甲和乙分别是什么？"]])
def test_scope_change_never_exposes_previous_history(history: list[str]) -> None:
    current = "请问它的默认值是多少？"
    result = resolve_question(current, history, True)
    assert result.query == current and result.reference_status == "scope_changed"
    assert result.reference_history == ()


@pytest.mark.parametrize(
    "prefix",
    [
        "换个话题：",
        "另一个问题，",
        "另外一个问题：",
        "新问题：",
        "New topic: ",
        "Another question: ",
        "Switch topics: ",
        "On another topic, ",
    ],
)
def test_explicit_topic_change_clears_old_history_even_with_new_reference(
    prefix: str,
) -> None:
    current = prefix + "它的默认值是多少？"
    result = resolve_question(current, ["旧服务的重试次数？"], False)
    assert result.query == current and result.reference_status == "missing"
    assert result.reference_history == ()


@pytest.mark.parametrize("prefix", ["换个话题：", "New topic: "])
def test_explicit_new_independent_topic_does_not_carry_reference_metadata(
    prefix: str,
) -> None:
    current = prefix + "数据库的连接数在哪里配置？"
    result = resolve_question(current, ["旧服务的重试次数？"], False)
    assert result.query == current and result.reference_status is None
    assert result.reference_history == ()


@pytest.mark.parametrize(
    "question",
    [
        "它的默认值是多少？",
        "这里先说连接超时，它的默认值是多少？",
        "For the connection timeout, what is its default?",
    ],
)
def test_multiple_topics_remain_complete_candidates_instead_of_being_rejected(
    question: str,
) -> None:
    previous = "重试间隔和连接超时分别在哪配置？"
    result = resolve_question(question, [previous], False)
    assert result.reference_status == "candidate"
    assert result.reference_history == (previous,)
    assert previous in result.query and question in result.query


def test_followup_chain_keeps_full_questions_and_current_constraints() -> None:
    current = "那失败时呢？不要重启。"
    history = ["它默认是多少？", "星桥上传模块的重试间隔？"]
    result = resolve_question(current, history, False)
    assert result.reference_status == "candidate"
    assert result.reference_history == tuple(history)
    assert all(question in result.query for question in [current, *history])
    assert result.query.index(history[1]) < result.query.index(history[0])


def test_later_pronoun_in_a_self_contained_turn_does_not_pull_in_an_older_topic() -> (
    None
):
    previous = "北区水泵额定流量是多少？它的功率有多大？"
    history = [previous, "冬季采暖时间？"]
    result = resolve_question("那流量降低后呢？", history, False)
    assert result.reference_history == (previous,)
    assert "采暖" not in result.query


def test_elliptical_followup_preserves_the_subject_and_comparison_chain() -> None:
    history = ["周末呢？", "工作日停车有多长的免费时段？"]
    result = resolve_question("两者相差几分钟？", history, False)
    assert result.reference_history == tuple(history)
    assert all(item in result.query for item in history)


def test_comparison_fragment_uses_only_a_connected_history() -> None:
    history = ["周末呢？", "工作日停车有多长的免费时段？"]
    current = "差多少分钟？"
    result = resolve_question(current, history, False, history_is_chain=True)
    assert result.reference_history == tuple(history)
    assert not resolve_question(current, history, False).reference_history


@pytest.mark.parametrize(
    ("previous", "current"),
    [
        ("冷藏库夜班的交接清单由谁填写？", "交接清单如何归档？"),
        ("Which team owns optical calibration?", "Calibration frequency?"),
        ("新仓库报损时需要哪些手续？", "在运输途中损坏时？"),
        ("中继器 v1.0 的供电要求？", "v2.0？"),
    ],
)
def test_short_task_fragments_do_not_require_a_pronoun(
    previous: str, current: str
) -> None:
    result = resolve_question(current, [previous, "无关旧任务"], False)
    assert result.reference_history == (previous,)
    assert result.query.endswith(f"\n追问：{current}")
    assert "无关旧任务" not in result.query
    assert "v1.0" not in result.query


@pytest.mark.parametrize(
    "current",
    [
        "东站交接清单如何审核？",
        "西站交接清单如何归档？",
        "新问题：交接清单如何归档？",
        "请介绍交接清单。",
        "食堂开放时间？",
    ],
)
def test_shared_suffix_or_older_topic_does_not_start_a_followup(current: str) -> None:
    history = ["东站交接清单如何审核？", "食堂开放时间多久？"]
    result = resolve_question(current, history, False)
    assert result.query == current and not result.reference_history


def test_shared_prefix_or_attribute_does_not_link_different_subjects() -> None:
    result = resolve_question(
        "南区三号库面积是多少？", ["南区一号库容量是多少？"], False
    )
    assert not result.reference_history
    assert not shares_source_topic("乙设备最大电流？", ["甲设备最大电流为 1 A。"])
    assert not shares_source_topic(
        "乙设备在低温环境下工作，最大电流多少？",
        ["甲设备在低温环境下工作，最大电流为 1 A。"],
    )


def test_condition_can_precede_the_link_to_the_active_task() -> None:
    previous = "蓝线和绿线各发车几次？请按周末班次计算。"
    current = "下雨的情况下，周末班次还照常发车吗？"
    assert resolve_question(current, [previous], False).reference_history == (previous,)
    assert shares_source_topic(current, ["绿线周末班次每小时发车一次。"])
    assert not shares_source_topic(current, ["绿线周末", "车站发车"])


def test_comparison_after_version_switch_uses_only_the_requested_pair() -> None:
    history = ["v3.1？", "v2.5？", "涂层工艺 v1.0 烘干时间？"]
    result = resolve_question(
        "两个版本相差几分钟？", history, False, history_is_chain=True
    )
    assert result.reference_history == tuple(history)
    assert "v3.1" in result.query and "v2.5" in result.query
    assert "v1.0" not in result.query


def test_explicit_pair_does_not_reactivate_an_older_version() -> None:
    history = ["对比 v2.5 和 v3.1 的时间。", "涂层工艺 v1.0 烘干时间？"]
    result = resolve_question("两版相差多少？", history, False, history_is_chain=True)
    assert history[0] in result.query and "v1.0" not in result.query


def test_extending_a_comparison_keeps_the_operands_across_turns() -> None:
    previous = "按一季度和二季度的水质报告，哪一组样本平均浓度更高？"
    current = "再把第三批也加进来，哪个样品的检测值最高？"
    result = resolve_question(current, [previous], False)
    assert result.reference_history == (previous,)
    followup = resolve_question(
        "只看后一份，最低值出现在哪个月？",
        [current, previous],
        False,
        history_is_chain=True,
    )
    assert previous in followup.query and current in followup.query
    assert not resolve_question(current, [previous], True).reference_history


def test_comparison_after_a_condition_change_keeps_the_original_baseline() -> None:
    previous = "用 v2.1 测试缓存耗时，每批 200 条。"
    extra = "再把 v3.0 也加进来，耗时排序如何？"
    assert previous in resolve_question(extra, [previous], False).query
    current = "换成 v3.0 再跑一遍，和之前相比差多少？"
    assert previous in resolve_question(current, [previous], False).query
    change = "改成 400 条，比原来增加多少？"
    assert previous in resolve_question(change, [previous], False).query


def test_calendar_dates_are_not_split_by_quantity_updates() -> None:
    previous = "对照 2022 年 4 月 7 日的巡检记录，压差多大？"
    current = "改成 2023 年 10 月 2 日，和上次比有变化吗？"
    assert previous in resolve_question(current, [previous], False).query
    other = "改成 2023 年 8 月 5 日的记录。"
    assert previous in resolve_question(other, [previous], False).query


def test_dated_versions_change_as_a_unit_and_survive_comparison() -> None:
    previous = "计价表 2022 年 4 月 7 日版，按 2021 年开工的项目算。"
    current = "2023 年 10 月版？"
    selected = resolve_question("按 " + current, [previous], False)
    assert "2021 年开工" in selected.query
    assert "2022" not in selected.query and "4 月" not in selected.query
    history = ["2023年10月版？", current, previous, "2017年版？"]
    comparison = resolve_question("两版差多少？", history, False, history_is_chain=True)
    assert previous in comparison.query and "2017" not in comparison.query


def test_repeated_topic_and_empty_version_fragment_do_not_inflate_query() -> None:
    previous = "水泵 v1 的出口压力？"
    history = ["v2？", previous, previous]
    result = resolve_question("v3？", history, False, history_is_chain=True)
    assert result.reference_history == tuple(history)
    assert result.query.count("水泵") == 1
    assert "；？" not in result.query


@pytest.mark.parametrize("current", ["两者差多少？", "差额是多少？", "这两版呢？"])
def test_comparison_uses_two_distinct_versions_across_turns(current: str) -> None:
    history = ["版本 3.0 的单价呢？", "v3.0？", "v2.0？", "涂层工艺 v1.0 的单价？"]
    result = resolve_question(current, history, False, history_is_chain=True)
    assert result.reference_history == tuple(history)
    assert "v2.0" in result.query and "3.0" in result.query
    assert "v1.0" not in result.query


def test_recalculation_uses_latest_quantity_without_changing_originals() -> None:
    history = [
        "把运量改为 75 吨。",
        "与 v2.1 相比，每批差额多少？",
        "青线 v1.2 运量为 40 吨，运距 12 公里，费用多少？",
    ]
    current = "按 90 吨重新算一次。"
    result = resolve_question(current, history, False, history_is_chain=True)
    assert result.reference_history == tuple(history)
    assert all(
        term in result.query for term in ("青线", "v1.2", "v2.1", "12 公里", current)
    )
    assert "40 吨" not in result.query and "75 吨" not in result.query
    later = resolve_question("差额是多少？", history, False, history_is_chain=True)
    assert "75 吨" in later.query and "40 吨" not in later.query


def test_quantity_update_preserves_other_conditions_with_the_same_unit() -> None:
    previous = "甲乙两线运量为 40 吨，限重不得超过 100 吨，费用多少？"
    named = resolve_question("运量改为 60 吨，重新计算。", [previous], False)
    assert "40 吨" not in named.query and "100 吨" in named.query
    ambiguous = resolve_question("按 60 吨重新算。", [previous], False)
    assert previous in ambiguous.query


def test_new_quantity_keeps_conditions_with_a_shared_unit_prefix() -> None:
    previous = "运量为 40 公斤，运距 12 公里，费用多少？"
    result = resolve_question("按 60 公斤重新算。", [previous], False)
    assert "40 公斤" not in result.query and "12 公里" in result.query


def test_change_of_condition_belongs_to_the_existing_task() -> None:
    previous = "纸箱和木箱的装载量按 80 件算，各要多少钱？"
    current = "装载量调整为 125 件，分别要支付多少运费？"
    assert resolve_question(current, [previous], False).reference_history == (previous,)
    independent = "冷库容量调整为 125 件，分别要支付多少运费？"
    assert not resolve_question(independent, [previous], False).reference_history


def test_bare_quantity_and_comparison_use_the_existing_operands() -> None:
    previous = "纸箱和木箱各运 80 件需要多少钱？"
    for current in ("按 125 件重新算一次运费。", "差额是多少？"):
        assert resolve_question(current, [previous], False).reference_history == (
            previous,
        )
    assert not resolve_question("按 5 年算收益。", [previous], False).reference_history
    assert not resolve_question("差额是多少？", ["几点关门？"], False).reference_history


def test_task_fragment_never_uses_other_scope() -> None:
    current = "交接清单如何归档？"
    result = resolve_question(current, ["东站交接清单如何审核？"], True)
    assert result.query == current and not result.reference_history


def test_reference_history_stops_at_latest_explicit_topic_boundary() -> None:
    recent = "换个话题：数据库的连接数在哪里配置？"
    result = resolve_question("那默认是多少？", [recent, "不应继承的旧主题"], False)
    assert result.reference_status == "candidate" and result.reference_history == (
        recent,
    )
    assert "不应继承" not in result.query


@pytest.mark.parametrize(
    "history",
    [
        ["只有它的默认值？"],
        ["它默认是多少？"] * 6 + ["第七条才有具体主题"],
        ["X" * 1201],
        ["它" + "x" * 700, "并列对象" + "x" * 700],
        ["New topic: what about it?", "不能越过新话题边界的内容"],
    ],
)
def test_incomplete_or_oversized_context_is_limited_without_partial_candidates(
    history: list[str],
) -> None:
    current = "它在 ERR-503 时怎么办？不要重启。"
    result = resolve_question(current, history, False)
    assert result.reference_status == "limited"
    assert result.query == current and result.reference_history == ()


def test_query_limit_never_truncates_current_question() -> None:
    current = "它怎么配置？" + "保留条件" * 1020
    result = resolve_question(current, ["有具体主题的历史？"], False)
    assert result.reference_status == "limited"
    assert result.query == current and result.reference_history == ()


def test_empty_history_entries_do_not_invent_a_usable_context() -> None:
    current = "它怎么配置？"
    result = resolve_question(current, ["", "   "], False)
    assert result.reference_status == "missing"
    assert result.query == current and result.reference_history == ()


def test_six_complete_questions_can_fit_without_reading_seventh() -> None:
    history = ["那下一步呢？"] * 5 + ["控制器的连接参数？", "不应读取的更早主题"]
    result = resolve_question("那失败时呢？", history, False)
    assert result.reference_status == "candidate" and result.reference_history == tuple(
        history[:6]
    )
    assert "不应读取" not in result.query


@pytest.mark.parametrize(
    ("current", "previous", "old_version", "new_version"),
    [
        ("那 v2.0 呢？", "星桥 v1.0 的超时设置是多少？", "v1.0", "v2.0"),
        (
            "如果切回 1.0，这个天数应怎样调整？",
            "星桥版本 2.0 的日志保留多久？",
            "2.0",
            "1.0",
        ),
        ("What about version 2.0?", "Coordinator version 1.0 timeout?", "1.0", "2.0"),
        (
            "For it, use version v2.0.",
            "Coordinator version v1.0 timeout?",
            "v1.0",
            "v2.0",
        ),
    ],
)
def test_positive_current_version_updates_retrieval_but_preserves_raw_history(
    current: str, previous: str, old_version: str, new_version: str
) -> None:
    result = resolve_question(current, [previous], False)
    assert result.reference_status == "candidate"
    assert new_version in result.query and old_version not in result.query
    assert current in result.query and result.reference_history == (previous,)


@pytest.mark.parametrize(
    "current",
    [
        "它不要使用 v2.0，应怎样配置？",
        "它不能用版本 2.0，默认值是多少？",
        "For it, do not use version 2.0.",
        "What about it, except v2.0?",
        "For it, avoid using version 2.0.",
    ],
)
def test_negative_new_version_does_not_erase_prior_positive_version(
    current: str,
) -> None:
    previous = "星桥 v1.0 的超时设置是多少？"
    result = resolve_question(current, [previous], False)
    assert result.reference_status == "candidate"
    assert "v1.0" in result.query and current in result.query
    assert result.reference_history == (previous,)


def test_version_replacement_preserves_exclusions_ip_thresholds_and_error_codes() -> (
    None
):
    previous = (
        "星桥 v1.0 连接 127.0.0.1，禁止使用版本 0.9，阈值0.5，错误ERR-503如何处理？"
    )
    current = "它在 v2.3 失败时怎么办？不要重启，不要用 v2.0。"
    result = resolve_question(current, [previous], False)
    assert result.reference_status == "candidate" and "v1.0" not in result.query
    assert all(
        text in result.query
        for text in ["127.0.0.1", "禁止使用版本 0.9", "阈值0.5", "ERR-503", current]
    )
    assert result.reference_history == (previous,)


def test_english_prior_version_exclusion_is_retained() -> None:
    previous = "Coordinator version 1.0 timeout, not version 0.9?"
    result = resolve_question("What about version 2.0?", [previous], False)
    assert result.reference_status == "candidate"
    assert "1.0" not in result.query and "not version 0.9" in result.query


def test_new_version_does_not_delete_unmarked_numeric_parameters() -> None:
    previous = "阈值0.5的设置、2.0的系数和地址127.0.0.1如何配置？"
    current = "它在版本 3.0 中应怎样配置？"
    result = resolve_question(current, [previous], False)
    assert result.reference_status == "candidate"
    assert all(text in result.query for text in ("0.5", "2.0", "127.0.0.1", current))
    assert result.reference_history == (previous,)


def test_negated_version_switch_does_not_erase_prior_positive_version() -> None:
    current = "它不要切回 2.0，默认值是多少？"
    result = resolve_question(current, ["客户端 v1.0 的超时设置是多少？"], False)
    assert result.reference_status == "candidate" and "v1.0" in result.query


@pytest.mark.parametrize(
    "question",
    [
        "换个话题，它怎么用？",
        "换一件事，今天有什么安排？",
        "请问，另一个问题：它怎么用？",
        "New topic: what is the timeout?",
        "Switch topics: cache policy",
        "Please, let's change the topic: timeout settings",
    ],
)
def test_shared_topic_switch_detection_accepts_explicit_switches(question: str) -> None:
    from zhiju.chat import followups

    assert getattr(followups, "is_topic_switch", None) is not None
    assert followups.is_topic_switch(question)


@pytest.mark.parametrize(
    "question",
    [
        "2",
        "后者",
        "它怎么用？",
        "Explain the new topic field",
        "Not another question: keep this setting.",
    ],
)
def test_shared_topic_switch_detection_does_not_infer_switch_from_body(
    question: str,
) -> None:
    from zhiju.chat import followups

    assert getattr(followups, "is_topic_switch", None) is not None
    assert not followups.is_topic_switch(question)
