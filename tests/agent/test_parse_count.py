"""中文数量词（006 P1-8）。

「造二十个机枪兵」此前被解析成 2（正则只吃单个汉字），十一 会被当成 10。数量词是
玩家最直觉的表达，错一位就是"说二十造两个"。
"""

from __future__ import annotations

from agent.skills import parse_count


def test_plain_arabic_digits() -> None:
    assert parse_count("造3个机枪兵", cap=100) == 3


def test_single_chinese_digit() -> None:
    assert parse_count("造三个机枪兵", cap=100) == 3


def test_ten_alone() -> None:
    assert parse_count("造十个机枪兵", cap=100) == 10


def test_eleven() -> None:
    assert parse_count("造十一个机枪兵", cap=100) == 11


def test_twenty() -> None:
    assert parse_count("造二十个机枪兵", cap=100) == 20


def test_twenty_three() -> None:
    assert parse_count("造二十三个机枪兵", cap=100) == 23


def test_the_parser_does_not_truncate() -> None:
    """截断由执行层做并说明（MACRO_COUNT_CAP）；解析器悄悄砍成 8 就是"说好的二十变八个"。"""
    assert parse_count("造二十个机枪兵") == 20


def test_an_explicit_cap_is_still_honoured() -> None:
    assert parse_count("造二十个机枪兵", cap=8) == 8


def test_vague_words_still_mean_a_few() -> None:
    assert parse_count("多造点农民") == 3


def test_no_count_falls_back_to_default() -> None:
    assert parse_count("造机枪兵") == 1
