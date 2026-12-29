"""Protoss warp-in timings: measured for the zealot, still honest about the rest.

ADR-0036 refused to invent warp cooldowns and reported a named model gap instead. The
zealot's is now measured (tools/measure_warp.py: 13 arrivals, 12 consecutive gaps, all
23.57s), so the projection uses it - and the gap must keep firing for every warp-in unit
that has NOT been measured, or a half-filled table would quietly look complete.
"""

from __future__ import annotations

import pytest

from game.catalog import GameCatalog
from game.coordinates import GridPos, Placement, Point2
from game.state import BuildingInstance, GameState, PlayerState, UnitInstance
from mechanics import get_mechanics
from mechanics.protoss import WARP_GATE_GAP, WARP_GATE_RESEARCH, WARP_IN_SECONDS


@pytest.fixture(scope="module")
def catalog() -> GameCatalog:
    return GameCatalog.load_all()


def _state(upgrades: tuple[str, ...] = ()) -> GameState:
    units = (UnitInstance("p1", "protoss/probe", 0, Point2(10.0, 10.0), 20.0, 20.0),)
    buildings = (
        BuildingInstance(
            building_ref="g1",
            type_ref="protoss/gateway",
            owner=0,
            placement=Placement.explicit(GridPos(10, 10), 3),
            hp=500.0,
            hp_max=500.0,
            progress=1.0,
        ),
    )
    return GameState(
        game_time=0.0,
        seq=0,
        tick=0,
        players={0: PlayerState(player_id=0, race="protoss", minerals=500, vespene=0, supply_used=1, supply_cap=15)},
        units=units,
        buildings=buildings,
        map_layers={},
        upgrades=upgrades,
    )


def test_zealot_uses_the_measured_warp_cooldown_once_researched(catalog: GameCatalog) -> None:
    mech = get_mechanics("protoss")
    zealot = catalog.units["protoss/zealot"]
    before = mech.production_time(zealot, _state(), catalog)
    after = mech.production_time(zealot, _state(upgrades=(WARP_GATE_RESEARCH,)), catalog)
    assert before == mech.build_time(zealot), "without the research it is still a gateway build"
    assert after == WARP_IN_SECONDS["protoss/zealot"] == 23.57
    assert after != before, "the whole point is that warping is not the build time"


def test_an_unmeasured_warp_unit_keeps_the_gateway_time(catalog: GameCatalog, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """No entry in the table means no knowledge, and no knowledge means no invented number.

    All six gateway units are measured now, so this simulates the case that matters for the
    future: a unit the table does not know about must fall back, never guess.
    """
    from mechanics import protoss

    trimmed = {k: v for k, v in protoss.WARP_IN_SECONDS.items() if k != "protoss/stalker"}
    monkeypatch.setattr(protoss, "WARP_IN_SECONDS", trimmed)
    mech = get_mechanics("protoss")
    stalker = catalog.units["protoss/stalker"]
    researched = mech.production_time(stalker, _state(upgrades=(WARP_GATE_RESEARCH,)), catalog)
    assert researched == mech.build_time(stalker)


def test_every_gateway_unit_is_measured_so_the_gap_is_silent(catalog: GameCatalog) -> None:
    mech = get_mechanics("protoss")
    gateway_units = [e.id for e in catalog.units if "protoss/gateway" in (e.produced_by or ())]
    assert gateway_units, "the catalog should know which units a gateway makes"
    assert [u for u in gateway_units if u not in WARP_IN_SECONDS] == []
    assert mech.model_gaps(_state(upgrades=(WARP_GATE_RESEARCH,)), catalog) == []


def test_the_gap_comes_back_when_a_unit_is_missing(catalog: GameCatalog, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Silence must be derived, not hardcoded: drop one row and the warning returns."""
    from mechanics import protoss

    trimmed = {k: v for k, v in protoss.WARP_IN_SECONDS.items() if k != "protoss/adept"}
    monkeypatch.setattr(protoss, "WARP_IN_SECONDS", trimmed)
    mech = get_mechanics("protoss")
    assert mech.model_gaps(_state(upgrades=(WARP_GATE_RESEARCH,)), catalog) == [WARP_GATE_GAP]


def test_the_two_measured_tiers_are_distinct(catalog: GameCatalog) -> None:
    """Basic gateway units sit near 23s and templars near 35s.

    This is the check that the measurement is unit-specific rather than an artefact of the
    harness: if every unit had come back identical, the number would have been suspect.
    """
    basic = WARP_IN_SECONDS["protoss/zealot"]
    templar = WARP_IN_SECONDS["protoss/high_templar"]
    assert templar > basic * 1.4, (basic, templar)


def test_a_non_warp_unit_is_unaffected_by_the_research(catalog: GameCatalog) -> None:
    """Robotics and stargate units do not warp in; the research must not touch them."""
    mech = get_mechanics("protoss")
    for type_id in ("protoss/immortal", "protoss/void_ray"):
        entry = catalog.units.get(type_id)
        if entry is None:
            continue
        assert mech.production_time(entry, _state(upgrades=(WARP_GATE_RESEARCH,)), catalog) == mech.build_time(entry)


def test_other_races_ignore_the_new_hook(catalog: GameCatalog) -> None:
    for race, type_id in (("terran", "terran/marine"), ("zerg", "zerg/zergling")):
        mech = get_mechanics(race)
        entry = catalog.units[type_id]
        assert mech.production_time(entry, _state(), catalog) == mech.build_time(entry)


def test_the_warp_gate_building_is_in_the_catalog(catalog: GameCatalog) -> None:
    """ADR-0036 listed the missing entry as its own data gap."""
    entry = catalog.buildings.get("protoss/warp_gate")
    assert entry is not None
    assert entry.sc2_name == "WARPGATE"
    assert entry.morphs_from == "protoss/gateway"
