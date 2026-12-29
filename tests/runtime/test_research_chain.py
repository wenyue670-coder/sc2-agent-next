"""研究队列的 break 位置（潜伏 bug）。

plan_macro 的科技循环里 break 写在 if 外面：第一个科技研究不了（缺建筑/缺钱）时，
后面的永远不被考虑。当前三族各自只有一个科技，所以现在看不出来——加第二个就会显形。
"""

from __future__ import annotations

from typing import Any

import pytest

import runtime.macro as macro
from game import BuildingInstance, GameCatalog, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance
from runtime.macro import MacroConfig, plan_macro

CATALOG = GameCatalog.load_all()


def _unit(ref: str, type_ref: str) -> UnitInstance:
    return UnitInstance(unit_ref=ref, type_ref=type_ref, owner=0, pos=Point2(0.0, 0.0), hp=45.0, hp_max=45.0)


def _building(ref: str, type_ref: str) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(0, 0), 3),
        hp=1000.0,
        hp_max=1000.0,
        progress=1.0,
    )


def _state(buildings: tuple[BuildingInstance, ...]) -> GameState:
    return GameState(
        seq=1,
        game_time=60.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=2000, vespene=2000, supply_used=1, supply_cap=20)},
        units=(_unit("scv1", "terran/scv"),),
        buildings=buildings,
        map_layers={},
    )


@pytest.fixture()
def two_upgrades(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend terran has two upgrades, the first one needing a building we do not have."""
    types = macro._race_types("terran")
    types["research_upgrades"] = ["terran/banshee_cloak", "terran/stimpack"]
    monkeypatch.setattr(macro, "_race_types", lambda race: types)


def test_a_blocked_first_upgrade_does_not_hide_the_second(two_upgrades: None) -> None:
    # 只有兵营（stimpack 的来源），没有星港（banshee_cloak 的来源）
    state = _state((_building("bar1", "terran/barracks"),))
    intents = plan_macro(state, CATALOG, MacroConfig(enabled=True, race="terran", worker_target=0, army_target=0))
    researched = [i.type_ref for i in intents if i.kind == "research"]
    assert researched == ["terran/stimpack"], researched


def test_the_first_researchable_upgrade_is_the_one_chosen(two_upgrades: None) -> None:
    state = _state((_building("bar1", "terran/barracks"), _building("sp1", "terran/starport")))
    intents = plan_macro(state, CATALOG, MacroConfig(enabled=True, race="terran", worker_target=0, army_target=0))
    researched: list[Any] = [i.type_ref for i in intents if i.kind == "research"]
    assert len(researched) == 1, researched
