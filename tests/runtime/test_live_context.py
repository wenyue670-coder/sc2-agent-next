"""Live EvaluationContext wiring regression tests (004 remediation, phase 1a).

These lock the three semantics that were silently wrong in the live path:

1. ``_build_context`` supplies ``enemy_unit_positions`` (hostiles only, no neutrals);
2. ``region_center`` / ``enemy_center`` return None instead of a fabricated (0, 0);
3. ``has_ready_base`` means "own, finished town hall", not "any building exists".

Deleting any one of the ``_build_context`` wiring lines makes a test here fail.
"""

from __future__ import annotations

from flow.atoms import eval_predicate
from flow.compiler import compile_strategy
from flow.module_library import load_builtin_strategies
from game import (
    BuildingInstance,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
    Point2,
    UnitInstance,
)
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool

CATALOG = GameCatalog.load_all()

OWN_UNITS = (
    UnitInstance(unit_ref="scv1", type_ref="terran/scv", owner=0, pos=Point2(20.0, 20.0), hp=45, hp_max=45),
    UnitInstance(unit_ref="scv2", type_ref="terran/scv", owner=0, pos=Point2(22.0, 20.0), hp=45, hp_max=45),
)
ENEMY_UNITS = (
    UnitInstance(unit_ref="z1", type_ref="zerg/zergling", owner=1, pos=Point2(100.0, 100.0), hp=35, hp_max=35),
    UnitInstance(unit_ref="z2", type_ref="zerg/zergling", owner=1, pos=Point2(102.0, 100.0), hp=35, hp_max=35),
)
NEUTRAL_UNITS = (
    UnitInstance(
        unit_ref="g1",
        type_ref="neutral/vespene_geyser",
        owner=-1,
        pos=Point2(0.0, 200.0),
        hp=1,
        hp_max=1,
    ),
)


def _building(ref: str, type_ref: str, owner: int, progress: float = 1.0) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=owner,
        placement=Placement.explicit(GridPos(10, 10), 5),
        hp=1500,
        hp_max=1500,
        progress=progress,
    )


def _state(
    units: tuple[UnitInstance, ...] = OWN_UNITS + ENEMY_UNITS + NEUTRAL_UNITS,
    buildings: tuple[BuildingInstance, ...] = (),
) -> GameState:
    return GameState(
        seq=7,
        game_time=12.0,
        tick=7,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=2, supply_cap=15)},
        units=units,
        buildings=buildings,
        map_layers={},
    )


def _context(state: GameState, tactical: object | None = None):
    pool = UnitPool()
    pool.sync_from_state([u for u in state.units if u.owner == 0])
    groups = GroupManager(pool)
    groups.create_group(
        "G1",
        {"terran/scv": {"min": 1, "target": 2, "max": 2}},
        [u for u in state.units if u.type_ref == "terran/scv"],
    )
    executor = FlowRuntimeExecutor(groups, catalog=CATALOG)
    ir = compile_strategy(load_builtin_strategies()["worker_rush"], params={"unit_type": "terran/scv"})
    runtime_state = executor.attach("s1", ir, ["G1"])
    return executor._build_context(runtime_state, state, tactical)


def test_enemy_positions_exclude_own_and_neutral_units() -> None:
    ctx = _context(_state())
    assert ctx.enemy_unit_positions == [Point2(100.0, 100.0), Point2(102.0, 100.0)]


def test_enemy_center_is_the_hostile_centroid_not_the_map_origin() -> None:
    ctx = _context(_state())
    center = eval_predicate({"op": "enemy_center"}, ctx)
    assert center == Point2(101.0, 100.0)


def test_enemy_center_is_none_when_no_hostile_is_visible() -> None:
    ctx = _context(_state(units=OWN_UNITS + NEUTRAL_UNITS))
    assert eval_predicate({"op": "enemy_center"}, ctx) is None


def test_enemy_count_near_counts_only_hostiles() -> None:
    ctx = _context(_state())
    near_enemy = eval_predicate(
        {
            "op": "enemy_count_near",
            "args": [{"op": "const", "args": [Point2(101.0, 100.0)]}, {"op": "const", "args": [5]}],
        },
        ctx,
    )
    near_own = eval_predicate(
        {"op": "enemy_count_near", "args": [{"op": "group_center", "args": ["main"]}, {"op": "const", "args": [5]}]},
        ctx,
    )
    assert near_enemy == 2
    assert near_own == 0


def test_region_center_without_tactical_is_none_not_origin() -> None:
    ctx = _context(_state())
    assert eval_predicate({"op": "region_center", "args": ["main_base"]}, ctx) is None


def test_has_ready_base_requires_own_finished_town_hall() -> None:
    own_ready = _context(_state(buildings=(_building("b1", "terran/command_center", owner=0),)))
    own_building = _context(_state(buildings=(_building("b2", "terran/command_center", owner=0, progress=0.4),)))
    enemy_ready = _context(_state(buildings=(_building("b3", "zerg/hatchery", owner=1),)))
    own_non_town_hall = _context(_state(buildings=(_building("b4", "terran/barracks", owner=0),)))
    none_at_all = _context(_state())

    assert eval_predicate({"op": "has_ready_base"}, own_ready) is True
    assert eval_predicate({"op": "has_ready_base"}, own_building) is False
    assert eval_predicate({"op": "has_ready_base"}, enemy_ready) is False
    assert eval_predicate({"op": "has_ready_base"}, own_non_town_hall) is False
    assert eval_predicate({"op": "has_ready_base"}, none_at_all) is False


def test_has_ready_base_accepts_every_race_town_hall() -> None:
    for type_ref in ("terran/command_center", "terran/planetary_fortress", "protoss/nexus", "zerg/lair"):
        ctx = _context(_state(buildings=(_building("b", type_ref, owner=0),)))
        assert eval_predicate({"op": "has_ready_base"}, ctx) is True, type_ref


def test_catalog_is_required_to_decide_has_ready_base() -> None:
    """Without a catalog the atom cannot know what a town hall is; it must say False."""
    pool = UnitPool()
    groups = GroupManager(pool)
    executor = FlowRuntimeExecutor(groups)  # no catalog
    ir = compile_strategy(load_builtin_strategies()["worker_rush"], params={"unit_type": "terran/scv"})
    runtime_state = executor.attach("s1", ir, [])
    state = _state(buildings=(_building("b1", "terran/command_center", owner=0),))
    ctx = executor._build_context(runtime_state, state)
    assert ctx.town_hall_type_refs() == frozenset()
    assert eval_predicate({"op": "has_ready_base"}, ctx) is False
