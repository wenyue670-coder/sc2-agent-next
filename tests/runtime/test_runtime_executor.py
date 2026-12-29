"""FlowRuntimeExecutor tests (M6.5)."""

from __future__ import annotations

from flow.compiler import compile_strategy
from flow.module_library import load_builtin_strategies
from game import GameState, PlayerState, Point2, UnitInstance
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _game_state() -> GameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"m{i}",
            type_ref="terran/marine",
            owner=0,
            pos=Point2(float(i), 0.0),
            hp=45,
            hp_max=45,
        )
        for i in range(3)
    )
    return GameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=0, supply_cap=10)},
        units=units,
        buildings=(),
        map_layers={},
    )


def test_on_exit_release_releases_group() -> None:
    pool = UnitPool()
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, [])
    executor = FlowRuntimeExecutor(groups)
    ir = compile_strategy(
        load_builtin_strategies()["bio_push"],
        params={"min_marines": 1, "min_medivacs": 0, "target_region": "enemy_natural"},
    )
    executor.attach("s1", ir, ["G1"])
    empty = GameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=0, supply_cap=10)},
        units=(),
        buildings=(),
        map_layers={},
    )
    executor.step(empty)
    assert groups.get("G1").status == "released"


def test_worker_rush_uses_dynamic_unit_type() -> None:
    units = tuple(
        UnitInstance(
            unit_ref=f"p{i}",
            type_ref="protoss/probe",
            owner=0,
            pos=Point2(float(i), 0.0),
            hp=20,
            hp_max=20,
        )
        for i in range(2)
    )
    state = GameState(
        seq=1,
        game_time=0.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="protoss", minerals=0, vespene=0, supply_used=0, supply_cap=10)},
        units=units,
        buildings=(),
        map_layers={},
    )
    pool = UnitPool()
    pool.sync_from_state(list(units))
    groups = GroupManager(pool)
    groups.create_group("G1", {"protoss/probe": {"min": 1, "target": 2, "max": 2}}, list(units))
    executor = FlowRuntimeExecutor(groups)
    ir = compile_strategy(load_builtin_strategies()["worker_rush"], params={"unit_type": "protoss/probe"})
    executor.attach("s1", ir, ["G1"])
    executor.step(state)  # initializes timer
    emitted = executor.step(state)
    assert emitted, "worker_rush should emit an attack action on the second step"
    assert emitted[0]["type_ref"] == "protoss/probe"
    assert emitted[0]["action"] == "attack_move_to"


def test_advance_emits_once_and_dedup() -> None:
    pool = UnitPool()
    pool.sync_from_state(list(_game_state().units))
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/marine": {"min": 1, "target": 3, "max": 3}}, list(_game_state().units))
    executor = FlowRuntimeExecutor(groups)
    ir = compile_strategy(load_builtin_strategies()["bio_push"])
    state = executor.attach(
        "s1", ir, ["G1"], params={"min_marines": 1, "min_medivacs": 0, "target_region": "enemy_natural"}
    )
    state.active_step_id = "advance"
    first = executor.step(_game_state())
    second = executor.step(_game_state())
    assert len(first) >= 1
    assert second == []
