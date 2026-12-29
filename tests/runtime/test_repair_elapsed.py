import pytest

from flow.atoms import eval_predicate
from flow.ir import FlowIR, StepIR
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import state


@pytest.mark.parametrize("start", [0.0, 1.0])
def test_elapsed_advances_from_zero_and_nonzero_start(start):
    executor = FlowRuntimeExecutor(GroupManager(UnitPool()))
    ir = FlowIR(initial_step="s", steps=[StepIR("s", {}, [])])
    runtime = executor.attach("i", ir, [])
    executor.step(state(t=start))
    executor.step(state(t=start + 10))
    ctx = executor._build_context(runtime, state(t=start + 10))
    assert eval_predicate({"op": "strategy_elapsed"}, ctx) == 10
    assert eval_predicate({"op": "step_elapsed"}, ctx) == 10


def test_uninitialised_start_time_falls_back_to_game_time():
    """None means "not started yet": fall back to now (elapsed 0), never to a fixed 0."""
    executor = FlowRuntimeExecutor(GroupManager(UnitPool()))
    ir = FlowIR(initial_step="s", steps=[StepIR("s", {}, [])])
    runtime = executor.attach("i", ir, [])
    ctx = executor._build_context(runtime, state(t=5))
    assert ctx.strategy_start_time == 5
    assert ctx.step_start_time == 5
    assert eval_predicate({"op": "strategy_elapsed"}, ctx) == 0
    assert eval_predicate({"op": "step_elapsed"}, ctx) == 0
