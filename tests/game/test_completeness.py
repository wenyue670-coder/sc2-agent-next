"""M1 completeness checklist tests (M1-7, ADR-0003 §2)."""

from __future__ import annotations

import dataclasses

import pytest

from game import (
    BuildingInstance,
    GameState,
    GridPos,
    MapLayer,
    Placement,
    PlayerState,
    Point2,
    UnitInstance,
)
from game.completeness import (
    IncompleteInitialStateError,
    ensure_complete,
    missing_fields,
)


def make_state() -> GameState:
    player = PlayerState(1, "terran", 50, 0, 12, 15)
    unit = UnitInstance("u1", "terran/scv", 1, Point2(31.5, 31.5), 45.0, 45.0)
    building = BuildingInstance(
        "b1",
        "terran/command_center",
        1,
        Placement.explicit(GridPos(25, 25), 5),
        1500.0,
        1500.0,
    )
    layer = MapLayer("visibility", 1, 1, cells=((1.0,),))
    return GameState(
        seq=1,
        game_time=0.0,
        tick=10,
        players={1: player},
        units=(unit,),
        buildings=(building,),
        map_layers={"visibility": layer},
    )


def test_complete_state_has_no_missing_fields() -> None:
    state = make_state()
    assert missing_fields(state) == ()
    ensure_complete(state)


def test_missing_player_fields_are_named_exactly() -> None:
    state = make_state()
    player = state.players[1]
    broken = dataclasses.replace(state, players={1: dataclasses.replace(player, minerals=None)})  # type: ignore[arg-type]
    assert "players[1].minerals" in missing_fields(broken)


@pytest.mark.parametrize(
    ("field", "expected"),
    [
        ("seq", "seq"),
        ("game_time", "game_time"),
        ("tick", "tick"),
        ("players", "players"),
        ("units", "units"),
        ("buildings", "buildings"),
        ("map_layers", "map_layers"),
    ],
)
def test_missing_top_level_fields_are_named(field: str, expected: str) -> None:
    state = make_state()
    broken = dataclasses.replace(state, **{field: None})  # type: ignore[arg-type]
    missing = missing_fields(broken)
    assert expected in missing


def test_unresolved_building_placement_is_incomplete() -> None:
    state = make_state()
    building = state.buildings[0]
    broken_building = dataclasses.replace(building, placement=Placement.region("main_base"))
    broken = dataclasses.replace(state, buildings=(broken_building,))
    assert "buildings[0].placement" in missing_fields(broken)


def test_bad_unit_type_ref_is_incomplete() -> None:
    state = make_state()
    unit = state.units[0]
    broken = dataclasses.replace(state, units=(dataclasses.replace(unit, type_ref=None),))  # type: ignore[arg-type]
    assert "units[0].type_ref" in missing_fields(broken)


def test_ensure_complete_raises_incomplete_initial_state_with_field_names() -> None:
    state = make_state()
    broken = dataclasses.replace(state, map_layers=None)  # type: ignore[arg-type]
    with pytest.raises(IncompleteInitialStateError) as exc_info:
        ensure_complete(broken)
    assert exc_info.value.code == "INCOMPLETE_INITIAL_STATE"
    assert "map_layers" in str(exc_info.value)
    assert "map_layers" in exc_info.value.missing


def test_empty_units_and_buildings_are_still_complete() -> None:
    state = dataclasses.replace(make_state(), units=(), buildings=())
    assert missing_fields(state) == ()
