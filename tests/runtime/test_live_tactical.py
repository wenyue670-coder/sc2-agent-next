"""Live spatial model tests (004 remediation, phase 1b).

Locks the geometry -> MapModel -> SpatialIndex -> atom chain, i.e. that region atoms in
the live path receive real coordinates instead of no data, and that worker_rush aims at
the enemy start location while no hostile is visible (the normal state at game start,
because burnysc2 only reports currently visible enemy units).
"""

from __future__ import annotations

import pytest

from flow.atoms import eval_predicate
from flow.compiler import compile_strategy
from flow.module_library import load_builtin_strategies
from game import GameCatalog, GameState, PlayerState, Point2, UnitInstance
from runtime.action_intent import action_to_intent
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.live_tactical import build_live_map_model, region_center_or_none
from runtime.unit_pool import UnitPool
from tactical_map import SpatialIndex

CATALOG = GameCatalog.load_all()

MAIN_START = (30.0, 30.0)
ENEMY_START = (170.0, 170.0)


def _geometry() -> dict:
    """Geometry in the shape burnysc2 actually reports.

    start_locations holds the ENEMY starts only (SC2 API semantics), our own start is a
    separate field. A 1v1 ladder map therefore has exactly one entry here - the fixture
    used to carry two, which hid the fact that the live path derived no regions at all.
    """
    return {
        "map_size": {"width": 200, "height": 200},
        "playable_area": {"tl": {"x": 8, "y": 8}, "br": {"x": 192, "y": 192}},
        "pathing": [[1] * 25 for _ in range(25)],
        "pathing_step": 8,
        "height": [[100.0] * 25 for _ in range(25)],
        "height_step": 8,
        "player_start_location": {"x": MAIN_START[0], "y": MAIN_START[1]},
        "start_locations": [{"x": ENEMY_START[0], "y": ENEMY_START[1]}],
        "mineral_fields": [{"x": 44.0, "y": 44.0}, {"x": 156.0, "y": 156.0}],
        "vespene_geysers": [{"x": 46.0, "y": 46.0}, {"x": 154.0, "y": 154.0}],
    }


def _own_workers() -> tuple[UnitInstance, ...]:
    return tuple(
        UnitInstance(
            unit_ref=f"scv{i}",
            type_ref="terran/scv",
            owner=0,
            pos=Point2(MAIN_START[0] + i, MAIN_START[1]),
            hp=45,
            hp_max=45,
        )
        for i in range(3)
    )


def _state(units: tuple[UnitInstance, ...] | None = None, seq: int = 1) -> GameState:
    return GameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=3, supply_cap=15)},
        units=_own_workers() if units is None else units,
        buildings=(),
        map_layers={},
    )


def _tactical(state: GameState) -> SpatialIndex:
    model = build_live_map_model(_geometry(), state)
    assert model is not None
    return SpatialIndex(state, model, CATALOG)


def test_map_model_picks_our_start_as_main_base() -> None:
    tactical = _tactical(_state())
    main = tactical.region_center("main_base")
    enemy = tactical.region_center("enemy_base")
    assert main.distance(Point2(*MAIN_START)) <= 2.0, main
    assert enemy.distance(Point2(*ENEMY_START)) <= 2.0, enemy


def test_map_model_exposes_the_regions_the_builtin_strategies_ask_for() -> None:
    tactical = _tactical(_state())
    for region_id in ("main_base", "natural", "enemy_natural", "enemy_base", "ramp"):
        assert region_id in tactical.regions, region_id
        assert tactical.regions[region_id].contains_point(tactical.region_center(region_id))


def test_unknown_region_stays_strict_on_the_spatial_index() -> None:
    tactical = _tactical(_state())
    with pytest.raises(KeyError):
        tactical.region_center("no_such_region")
    assert region_center_or_none(tactical, "no_such_region") is None


def test_no_geometry_yields_no_model_instead_of_invented_regions() -> None:
    assert build_live_map_model(None, _state()) is None
    assert build_live_map_model({}, _state()) is None
    no_enemy_start = _geometry() | {"start_locations": []}
    assert build_live_map_model(no_enemy_start, _state()) is None


def test_single_enemy_start_is_enough_because_that_is_what_a_bot_sees() -> None:
    """Regression: SC2 reports one enemy start on a 1v1 map, and that must be enough.

    The real-machine run failed here first: requiring two entries in start_locations meant
    a standard ladder map produced no regions, so every region atom had no data and
    worker_rush never got a fallback target.
    """
    geometry = _geometry()
    assert len(geometry["start_locations"]) == 1
    model = build_live_map_model(geometry, _state())
    assert model is not None
    ids = {r.region_id for r in model.regions}
    assert {"main_base", "natural", "enemy_natural", "enemy_base", "ramp"} <= ids


def test_own_start_falls_back_to_unit_centroid_when_not_reported() -> None:
    geometry = _geometry() | {"player_start_location": None}
    model = build_live_map_model(geometry, _state())
    assert model is not None, "own units are enough to locate the main base"
    main = next(r for r in model.regions if r.region_id == "main_base")
    assert main.center.distance(Point2(*MAIN_START)) <= 3.0


def test_observer_shaped_geometry_still_works() -> None:
    """The planning API and older fixtures pass every start inside start_locations."""
    legacy = _geometry() | {
        "player_start_location": None,
        "start_locations": [
            {"x": MAIN_START[0], "y": MAIN_START[1]},
            {"x": ENEMY_START[0], "y": ENEMY_START[1]},
        ],
    }
    model = build_live_map_model(legacy, _state())
    assert model is not None
    main = next(r for r in model.regions if r.region_id == "main_base")
    enemy = next(r for r in model.regions if r.region_id == "enemy_base")
    assert main.center.distance(Point2(*MAIN_START)) <= 2.0
    assert enemy.center.distance(Point2(*ENEMY_START)) <= 2.0


def _worker_rush_executor(state: GameState):
    pool = UnitPool()
    pool.sync_from_state([u for u in state.units if u.owner == 0])
    groups = GroupManager(pool)
    groups.create_group(
        "G1",
        {"terran/scv": {"min": 1, "target": 3, "max": 3}},
        [u for u in state.units if u.type_ref == "terran/scv"],
    )
    executor = FlowRuntimeExecutor(groups, catalog=CATALOG)
    ir = compile_strategy(load_builtin_strategies()["worker_rush"], params={"unit_type": "terran/scv"})
    executor.attach("s1", ir, ["G1"])
    return executor


def test_worker_rush_targets_enemy_start_when_no_enemy_is_visible() -> None:
    state = _state()
    tactical = _tactical(state)
    executor = _worker_rush_executor(state)
    executor.step(state, tactical=tactical)  # arms the timer
    emitted = executor.step(state, tactical=tactical)
    assert emitted, "worker_rush must emit an attack action"
    target = emitted[0]["params"]["target"]
    assert target is not None, "target must not be empty when the enemy base is known"
    assert target != Point2(0, 0)
    assert target.distance(Point2(*ENEMY_START)) <= 2.0, target
    intent = action_to_intent(emitted[0], ["scv0"])
    assert intent is not None and intent.target == target


def test_worker_rush_prefers_visible_enemies_over_the_fallback() -> None:
    enemy = UnitInstance(
        unit_ref="z1",
        type_ref="zerg/zergling",
        owner=1,
        pos=Point2(120.0, 120.0),
        hp=35,
        hp_max=35,
    )
    state = _state(units=_own_workers() + (enemy,))
    tactical = _tactical(state)
    executor = _worker_rush_executor(state)
    executor.step(state, tactical=tactical)
    emitted = executor.step(state, tactical=tactical)
    assert emitted[0]["params"]["target"] == Point2(120.0, 120.0)


def test_worker_rush_emits_no_intent_when_nothing_is_known() -> None:
    """No geometry and no visible enemy: the action must not become a (0,0) command."""
    state = _state()
    executor = _worker_rush_executor(state)
    executor.step(state)
    emitted = executor.step(state)
    assert emitted, "the action itself is still emitted"
    assert emitted[0]["params"]["target"] is None
    assert action_to_intent(emitted[0], ["scv0"]) is None


def test_region_scoped_predicates_work_with_the_live_model() -> None:
    """These need regions (rectangles), not just centers - previously always false."""
    enemy_in_base = UnitInstance(
        unit_ref="z1",
        type_ref="zerg/zergling",
        owner=1,
        pos=Point2(*ENEMY_START),
        hp=35,
        hp_max=35,
    )
    state = _state(units=_own_workers() + (enemy_in_base,))
    tactical = _tactical(state)
    executor = _worker_rush_executor(state)
    ctx = executor._build_context(executor.strategies["s1"], state, tactical)

    assert eval_predicate({"op": "group_center_in_region", "args": ["main", "main_base"]}, ctx) is True
    assert eval_predicate({"op": "group_center_in_region", "args": ["main", "enemy_base"]}, ctx) is False
    assert eval_predicate({"op": "enemy_visible_in", "args": ["enemy_base"]}, ctx) is True
    assert eval_predicate({"op": "enemy_visible_in", "args": ["main_base"]}, ctx) is False


def test_coalesce_returns_the_first_available_value() -> None:
    ctx = _worker_rush_executor(_state())._build_context(
        _worker_rush_executor(_state()).strategies["s1"], _state(), None
    )
    node = {
        "op": "coalesce",
        "args": [{"op": "enemy_center"}, {"op": "const", "args": [Point2(5.0, 6.0)]}],
    }
    assert eval_predicate(node, ctx) == Point2(5.0, 6.0)
    assert eval_predicate({"op": "coalesce", "args": []}, ctx) is None
