"""B8: one broken strategy must not freeze every other strategy for the frame.

A runtime error used to propagate out of ``FlowRuntimeExecutor.step`` and the pipeline
logged it and emitted no actions at all - both strategies stood still.  The executor now
marks the failing instance FAILED and keeps stepping the rest.
"""

from __future__ import annotations

from flow.compiler import compile_strategy
from flow.ir import BranchIR, FlowIR, StepIR
from flow.schemas import BranchSpec, SlotSpec, StepSpec, StrategySpec
from game import GameState, Point2, UnitInstance
from game.state import PlayerState
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _unit(ref: str, x: float) -> UnitInstance:
    return UnitInstance(unit_ref=ref, type_ref="terran/marine", owner=0, pos=Point2(x, 0.0), hp=45, hp_max=45)


def _good_ir(binding: str):
    spec = StrategySpec(
        id="good",
        version=1,
        race=["terran"],
        display_name_zh="good",
        description_zh="good",
        group_slots=[SlotSpec(name="main")],
        params={},
        variables={},
        initial_step="s",
        steps=[
            StepSpec(
                step_id="s",
                branches=[
                    BranchSpec(
                        branch_id="b",
                        when=None,
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {
                                    "slot": "main",
                                    "type": "terran/marine",
                                    "action": "move_to",
                                    "params": {"target": {"op": "const", "args": [[50.0, 50.0]]}},
                                },
                            },
                            {"op": "exit_strategy", "args": ["done", "DONE"]},
                        ],
                    )
                ],
            )
        ],
        edges=[],
        on_exit="keep_idle",
    )
    return compile_strategy(spec, bindings={"main": binding})


def _bad_ir(binding: str) -> FlowIR:
    """Hand-built IR: compiles nowhere, but the executor must isolate it at runtime."""
    return FlowIR(
        source={"strategy_id": "bad"},
        initial_step="s",
        steps=[
            StepIR(
                step_id="s",
                locals={},
                branches=[
                    BranchIR(branch_id="b", when={"op": "not", "args": []}, do=[]),
                    BranchIR(branch_id="exit", when=None, do=[{"op": "exit_strategy", "args": ["failed", "X"]}]),
                ],
            )
        ],
        edges=[],
    )


def test_broken_strategy_is_marked_failed_and_the_healthy_one_still_acts() -> None:
    pool = UnitPool()
    first, second = _unit("a1", 10.0), _unit("b1", 20.0)
    pool.sync_from_state([first, second])
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, [first])
    groups.create_group("G2", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, [second])
    executor = FlowRuntimeExecutor(groups)
    executor.attach("bad", _bad_ir("G1"), ["G1"])
    executor.attach("good", _good_ir("G2"), ["G2"])
    state = GameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=2, supply_cap=14)},
        units=(first, second),
        buildings=(),
        map_layers={},
    )

    actions = executor.step(state)  # must not raise

    assert executor.strategies["bad"].status == "FAILED"
    bad_exit = executor.strategies["bad"].last_exit
    assert bad_exit is not None and bad_exit["reason"] == "RUNTIME_ERROR"
    assert executor.strategies["good"].status in {"RUNNING", "DONE"}
    assert [action["instance_id"] for action in actions] == ["good"]
