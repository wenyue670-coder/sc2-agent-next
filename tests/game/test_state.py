"""M1 state / coordinate / placement tests (ADR-0002 §3, ADR-0027)."""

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
    RawGameState,
    UnitInstance,
)


def test_point_distance_is_float_world_distance_not_grid() -> None:
    a = Point2(0.25, 1.75)
    b = Point2(3.25, 5.75)
    assert a.distance(b) == 5.0
    assert isinstance(a.x, float) and isinstance(a.y, float)


def test_grid_pos_requires_integers() -> None:
    assert GridPos(1, 2) == GridPos(1, 2)
    with pytest.raises(TypeError):
        GridPos(1.5, 2)  # type: ignore[arg-type]


def test_explicit_placement_derives_br_as_tl_plus_size_minus_one() -> None:
    placement = Placement.explicit(GridPos(10, 20), 3)
    assert placement.tl == GridPos(10, 20)
    assert placement.br == GridPos(12, 22)
    assert placement.resolved


def test_placement_rejects_mismatched_br() -> None:
    with pytest.raises(ValueError, match="br must equal"):
        Placement(kind="explicit", tl=GridPos(0, 0), br=GridPos(1, 1), size=3)


def test_placement_overlap_uses_closed_intervals() -> None:
    a = Placement.explicit(GridPos(0, 0), 2)  # cells x/y 0..1
    b = Placement.explicit(GridPos(2, 0), 2)  # cells x/y 2..3
    c = Placement.explicit(GridPos(1, 1), 2)  # touches a at edge/corner
    assert not a.overlaps(b)
    assert a.overlaps(c)
    assert a.contains(GridPos(1, 1))
    assert not a.contains(GridPos(2, 2))


def test_region_placement_is_unresolved_until_tactical_map_resolves_it() -> None:
    placement = Placement.region("main_base")
    assert not placement.resolved
    with pytest.raises(ValueError, match="unresolved"):
        placement.overlaps(Placement.explicit(GridPos(0, 0), 2))


def _state(**overrides):
    player = PlayerState(
        player_id=1,
        race="terran",
        minerals=50,
        vespene=0,
        supply_used=12,
        supply_cap=15,
    )
    unit = UnitInstance(
        unit_ref="u1",
        type_ref="terran/scv",
        owner=1,
        pos=Point2(31.5, 31.25),
        hp=45.0,
        hp_max=45.0,
    )
    building = BuildingInstance(
        building_ref="b1",
        type_ref="terran/command_center",
        owner=1,
        placement=Placement.explicit(GridPos(25, 25), 5),
        hp=1500.0,
        hp_max=1500.0,
    )
    layer = MapLayer(
        layer_id="visibility",
        width=3,
        height=3,
        cells=((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 0.0)),
    )
    values = dict(
        seq=7,
        game_time=8.5,
        tick=77,
        players={1: player},
        units=(unit,),
        buildings=(building,),
        map_layers={"visibility": layer},
    )
    values.update(overrides)
    return values


def test_raw_and_enriched_game_state_are_distinct_types() -> None:
    raw = RawGameState(**_state())
    enriched = GameState.from_raw(raw)
    assert raw.source == "raw"
    assert enriched.source == "enriched"
    assert not isinstance(enriched, RawGameState)
    assert isinstance(raw, RawGameState)


def test_game_state_has_no_race_specific_fields() -> None:
    field_names = {f.name for f in dataclasses.fields(GameState)}
    assert field_names == {
        "seq",
        "game_time",
        "tick",
        "players",
        "units",
        "buildings",
        "map_layers",
        "upgrades",
        "hazards",
    }
    assert {f.name for f in dataclasses.fields(RawGameState)} == field_names
    assert not any(name in field_names for name in ("terran", "protoss", "zerg"))
    unit_fields = {f.name for f in dataclasses.fields(UnitInstance)}
    assert "has_techlab" not in unit_fields


def test_unit_positions_are_not_rounded() -> None:
    unit = UnitInstance(
        unit_ref="u1",
        type_ref="terran/marine",
        owner=1,
        pos=Point2(31.25, 31.75),
        hp=40.0,
        hp_max=40.0,
    )
    assert unit.pos.x == 31.25 and unit.pos.y == 31.75


def test_map_layer_queries_cells_and_defaults_outside_bounds() -> None:
    layer = MapLayer(
        layer_id="power",
        width=2,
        height=2,
        cells=((1.0, 1.0), (1.0, 0.0)),
        default=0.0,
    )
    assert layer.get(GridPos(1, 1)) == 0.0
    assert layer.get(GridPos(0, 0)) == 1.0
    assert layer.get(GridPos(9, 9)) == 0.0
    with pytest.raises(ValueError, match="rows"):
        MapLayer(layer_id="bad", width=2, height=3, cells=((0.0, 0.0),))


def test_snapshots_are_frozen() -> None:
    state = GameState(**_state())
    with pytest.raises(AttributeError):
        state.seq = 8  # type: ignore[misc]


def test_unit_counts_by_stable_type() -> None:
    state = GameState(**_state())
    assert state.unit_counts() == {"terran/scv": 1}


def test_hazard_snapshot_is_transient_and_immutable() -> None:
    marker = ("area", Point2(3.5, 9), 1.25)
    raw = RawGameState(0, 0, 0, {}, (), (), {}, hazards=(marker,))
    assert GameState.from_raw(raw).hazards == (marker,)
    assert not GameState.from_raw(RawGameState(1, 1, 1, {}, (), (), {})).hazards
    with pytest.raises(dataclasses.FrozenInstanceError):
        raw.hazards = ()
