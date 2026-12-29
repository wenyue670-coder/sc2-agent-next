"""Scripted E2E scenarios (subset of plan/003 E2E)."""

from __future__ import annotations

from flow.compiler import compile_strategy
from flow.module_library import load_builtin_strategies
from game import GameState, PlayerState, Point2, UnitInstance
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _marines(n: int) -> list[UnitInstance]:
    return [
        UnitInstance(
            unit_ref=f"m{i}",
            type_ref="terran/marine",
            owner=0,
            pos=Point2(float(i), 0.0),
            hp=45,
            hp_max=45,
        )
        for i in range(n)
    ]


def _state(units: list[UnitInstance]) -> GameState:
    return GameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={
            0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=len(units), supply_cap=50)
        },
        units=tuple(units),
        buildings=(),
        map_layers={},
    )


def test_e2e_bio_push_formup_to_advance() -> None:
    units = _marines(12)
    pool = UnitPool()
    pool.sync_from_state(units)
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/marine": {"min": 1, "target": 12, "max": 12}}, units)
    executor = FlowRuntimeExecutor(groups)
    ir = compile_strategy(
        load_builtin_strategies()["bio_push"],
        params={"min_marines": 12, "min_medivacs": 0, "target_region": "enemy_natural"},
    )
    executor.attach("s1", ir, ["G1"])
    state = _state(units)
    actions = executor.step(state)
    assert executor.strategies["s1"].active_step_id == "advance"
    # The new step is evaluated on the next frame.
    actions = executor.step(state)
    assert any(a.get("action") == "move_to" for a in actions)


def test_e2e_two_groups_competition_deterministic() -> None:
    from runtime.allocator import AllocationRequest, TaskAllocator, Unit

    units = [Unit(id=f"m{i}", type_ref="terran/marine", pos=Point2(float(i), 0.0)) for i in range(8)]
    result = TaskAllocator().allocate(
        units,
        [
            AllocationRequest(
                request_id="a",
                group_id="A",
                share=60,
                seq=0,
                composition={"terran/marine": {"min": 0, "target": 10**9, "max": 10**9}},
            ),
            AllocationRequest(
                request_id="b",
                group_id="B",
                share=40,
                seq=1,
                composition={"terran/marine": {"min": 0, "target": 10**9, "max": 10**9}},
            ),
        ],
    )
    assert len(result.for_group("A")) == 5
    assert len(result.for_group("B")) == 3
