"""标签表与驱动层小修（006 P1-4 / P1-8）。

_known_by_tag 是"tag -> (owner, type_ref)"的缓存，专门给 on_unit_destroyed 用：
那个回调只拿得到 tag，单位对象已经没了（ADR-0035）。它此前只写不删，一局下来无限增长。
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest

from driver.real_game_port import _forget_unit_tag, _remember_unit_tag, _resolve_race, _zerg_larva

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class _FakeTypeId:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeUnit:
    def __init__(self, name: str) -> None:
        self.type_id = _FakeTypeId(name)


def test_remembered_tag_is_reported_then_forgotten() -> None:
    memory: dict[int, tuple[int, str | None]] = {}
    _remember_unit_tag(memory, 7, 0, "terran/marine")
    assert _forget_unit_tag(memory, 7) == (0, "terran/marine")
    assert memory == {}, "死亡单位必须从标签表里删掉，否则一局下来无限增长"


def test_forgetting_an_unknown_tag_defaults_to_enemy() -> None:
    assert _forget_unit_tag({}, 42) == (1, None)


def test_remembering_without_a_type_ref_stores_nothing() -> None:
    memory: dict[int, tuple[int, str | None]] = {}
    _remember_unit_tag(memory, 7, 0, None)
    _remember_unit_tag(memory, 0, 0, "terran/marine")
    assert memory == {}


def test_destroyed_handler_forgets_the_tag() -> None:
    """源码级闸：改回 .get() 就等于把泄漏放回来。"""
    source = (REPO_ROOT / "driver" / "real_game_port.py").read_text(encoding="utf-8")
    handler = source.split("async def on_unit_destroyed", 1)[1].split("async def ", 1)[0]
    assert "_forget_unit_tag" in handler


def test_zerg_larva_picks_the_larva() -> None:
    units: list[Any] = [_FakeUnit("DRONE"), _FakeUnit("LARVA"), _FakeUnit("LARVA")]
    assert _zerg_larva(units) is units[1]


def test_zerg_larva_is_none_without_one() -> None:
    assert _zerg_larva([_FakeUnit("DRONE")]) is None


def test_resolve_race_accepts_a_known_race() -> None:
    from sc2.data import Race

    assert _resolve_race("terran") is Race.Terran


def test_resolve_race_reports_unknown_races_readably() -> None:
    with pytest.raises(ValueError, match="unknown race"):
        _resolve_race("xelnaga")
