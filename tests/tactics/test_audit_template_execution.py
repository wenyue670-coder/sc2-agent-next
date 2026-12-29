from dataclasses import replace
from types import SimpleNamespace

from flow.atoms import EvaluationContext, eval_predicate
from flow.compiler import compile_strategy
from flow.executor import FlowExecutor
from game import Point2
from tactics import generate_strategy
from tests.support.repair_fixtures import state, unit


def context():
    world = state(t=1, units=[unit(str(i), x=0) for i in range(4)])
    tactical = SimpleNamespace(
        group_center=lambda units: Point2(sum(u.pos.x for u in units) / len(units), 0),
        region_center=lambda region: Point2(100, 0),
    )
    return EvaluationContext(
        game_state=world,
        groups={"main": [str(i) for i in range(4)]},
        unit_refs_by_type={"terran/marine": [str(i) for i in range(4)]},
        tactical=tactical,
        params={"min_units": 4, "engage_radius": 12, "attack_every_seconds": 2, "target_region": "enemy_natural"},
    )


def test_fallback_leaves_home_instead_of_immediately_declaring_target_clear():
    ir = compile_strategy(generate_strategy("枪兵走A", race="terran"))
    ctx, executor = context(), FlowExecutor()
    formed = executor.evaluate(ir, "formup", ctx).exit_event
    assert formed is not None
    assert formed["reason"] == "FORMED"
    assert "attack_timer" in ctx.timers
    for t in (2, 3, 4):
        ctx.game_state = replace(ctx.game_state, game_time=t)
        result = executor.evaluate(ir, "kite", ctx)
        assert result.exit_event is None
        assert result.actions and eval_predicate(result.actions[0]["params"]["target"], ctx) == Point2(100, 0)
    ctx.game_state = replace(ctx.game_state, units=tuple(replace(u, pos=Point2(100, 0)) for u in ctx.game_state.units))
    cleared = executor.evaluate(ir, "kite", ctx).exit_event
    assert cleared is not None
    assert cleared["reason"] == "TARGET_CLEAR"


def test_attack_branch_can_execute_on_first_contact():
    ir = compile_strategy(generate_strategy("枪兵走A", race="terran"))
    ctx, executor = context(), FlowExecutor()
    executor.evaluate(ir, "formup", ctx)
    ctx.enemy_unit_positions = [Point2(10, 0)]
    result = executor.evaluate(ir, "kite", ctx)
    assert result.branch_id == "b_attack"
    assert eval_predicate(result.actions[0]["params"]["target"], ctx) == Point2(10, 0)
