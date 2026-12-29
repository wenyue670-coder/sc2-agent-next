"""B5: actions from a second strategy instance must not be sent to the first instance's group.

The executor emitted actions without an owner id, and ``LivePipeline._submit_actions``
resolved every slot against ``self._ir`` (the first compiled IR).  With two instances both
slots are called "main", so instance #2's order became instance #1's order - it silently
commanded the wrong units.  This is the offline regression.
"""

from __future__ import annotations

from core.live_pipeline import LivePipeline, LivePipelineConfig
from core.serialization import flow_payload
from flow.compiler import compile_strategy
from flow.schemas import BranchSpec, SlotSpec, StepSpec, StrategySpec
from game import GameState, Point2, UnitInstance
from game.state import PlayerState
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool
from tests.support.fake_port import RecordingPort

TARGET = {"op": "const", "args": [[50.0, 50.0]]}


def _spec() -> StrategySpec:
    return StrategySpec(
        id="move_any",
        version=1,
        race=["terran"],
        display_name_zh="move",
        description_zh="move",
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
                                    "params": {"target": TARGET},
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


def _unit(ref: str, x: float) -> UnitInstance:
    return UnitInstance(unit_ref=ref, type_ref="terran/marine", owner=0, pos=Point2(x, 0.0), hp=45, hp_max=45)


def _wired() -> tuple[FlowRuntimeExecutor, GroupManager, UnitPool, GameState, list[dict]]:
    pool = UnitPool()
    first, second = _unit("a1", 10.0), _unit("b1", 20.0)
    pool.sync_from_state([first, second])
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, [first])
    groups.create_group("G2", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, [second])
    executor = FlowRuntimeExecutor(groups)
    executor.attach("inst1", compile_strategy(_spec(), bindings={"main": "G1"}), ["G1"])
    executor.attach("inst2", compile_strategy(_spec(), bindings={"main": "G2"}), ["G2"])
    state = GameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=2, supply_cap=14)},
        units=(first, second),
        buildings=(),
        map_layers={},
    )
    actions = executor.step(state)
    return executor, groups, pool, state, actions


def test_each_action_carries_its_instance_id() -> None:
    _executor, _groups, _pool, _state, actions = _wired()
    assert len(actions) == 2
    assert {action["instance_id"] for action in actions} == {"inst1", "inst2"}


def test_second_instance_action_commands_its_own_group() -> None:
    executor, groups, pool, state, actions = _wired()
    pipeline = LivePipeline(config=LivePipelineConfig(strategy_ref=None))
    port = RecordingPort()
    pipeline.port = port  # type: ignore[assignment]
    pipeline.groups = groups
    pipeline.pool = pool
    pipeline.executor = executor
    pipeline._ir = next(iter(executor.strategies.values())).ir
    pipeline._submit_actions(actions, state)
    refs = [intent.unit_refs for intent in port.submitted]
    assert refs == [("a1",), ("b1",)], refs


def test_flow_payload_keeps_last_actions_per_instance() -> None:
    executor, groups, _pool, _state, actions = _wired()
    payload = flow_payload(executor, groups, None, actions)
    by_instance = {entry["instance_id"]: entry["last_actions"] for entry in payload["strategies"]}
    assert [action["instance_id"] for action in by_instance["inst1"]] == ["inst1"]
    assert [action["instance_id"] for action in by_instance["inst2"]] == ["inst2"]
