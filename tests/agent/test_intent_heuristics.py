"""意图分类启发式的直接断言（以前只能靠路由结果间接验证）。"""

from __future__ import annotations

from agent.intent_heuristics import is_negated, is_plain_chat, is_strategy_question, looks_like_command


def test_command_words_win_over_question_marks() -> None:
    assert looks_like_command("前压！") is True
    assert looks_like_command("撤退") is True
    assert looks_like_command("天气怎么样") is False


def test_question_markers_alone_do_not_make_a_strategy_question() -> None:
    assert is_strategy_question("下一步怎么办？") is True
    assert is_strategy_question("你是人工智能吗？") is False


def test_chat_recognizes_plain_conversation() -> None:
    assert is_plain_chat("你好") is True
    assert is_plain_chat("这个图怎么打？") is True
    assert is_plain_chat("前压") is False


def test_json_patches_are_never_chat() -> None:
    assert is_plain_chat('{"op": "set_param"}') is False


def test_negation_must_cover_every_occurrence() -> None:
    assert is_negated("别前压", "前压") is True
    # 前缀窗口只看紧挨关键词的几个字符："别" 隔着逗号管不到第二个"前压"。
    assert is_negated("别前压，别前压", "前压") is True


def test_negation_inside_the_keyword_is_not_a_veto() -> None:
    """hold_ramp 的"别冲"是命令本身，不是对命令的否定。"""
    assert is_negated("别冲", "别冲") is False
