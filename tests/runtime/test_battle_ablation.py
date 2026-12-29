"""The experiment's factor switches keep the public default policy unchanged."""

from dataclasses import replace

from core.strategy_policy import strategy_macro
from flow.atoms import EvaluationContext
from game import GridPos, Placement, Point2
from runtime.battle_decisions import battle_parameters
from runtime.macro import MacroConfig
from tests.runtime.test_adaptive_battle import Regions, runtime, soldier
from tests.support.repair_fixtures import CATALOG, building, state


def context(s):
    front = [soldier(str(i), x=140, y=140) for i in range(8)]
    enemies = [replace(soldier(f"e{i}", owner=1, x=148, y=148, dps=40), type_ref="zerg/roach") for i in range(5)]
    expansion = replace(building("exp", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(100, 20), 5))
    world = state(t=240, minerals=2000, units=[*front, *enemies], buildings=[expansion])
    return EvaluationContext(
        world, groups={"main": [u.unit_ref for u in front]}, params=s.ir.params, catalog=CATALOG, tactical=Regions()
    )


def test_default_policy_is_identical_to_explicit_full_policy():
    first, second = runtime(), runtime()
    a, b = context(first), context(second)
    assert battle_parameters(first, a) == battle_parameters(
        second, b, adaptive_battle=True, adaptive_targeting=True, adaptive_composition=True
    )
    assert first.variables == second.variables
    config = MacroConfig(worker_target=20)
    assert strategy_macro(config, "sustain_push", a.game_state, first) == strategy_macro(
        config, "sustain_push", b.game_state, second, adaptive_production=True, adaptive_composition=True
    )


def test_production_only_keeps_fixed_battle_but_scales_capacity():
    s = runtime()
    ctx = context(s)
    params = battle_parameters(s, ctx, adaptive_battle=False, adaptive_targeting=False, adaptive_composition=False)
    assert params["_battle_ready"] and not params["_battle_withdraw"] and params["_battle_required"] == 8
    assert "_battle_target" not in params and "_battle" not in s.variables
    config = strategy_macro(
        MacroConfig(worker_target=20),
        "sustain_push",
        ctx.game_state,
        s,
        adaptive_production=True,
        adaptive_composition=False,
    )
    assert config.production_building_target == 6 and config.army_target == 48
    assert config.adaptive_training and not config.infantry_anti_armor


def test_feedback_group_keeps_fixed_goal_and_no_composition_memory():
    s = runtime()
    ctx = context(s)
    params = battle_parameters(s, ctx, adaptive_targeting=False, adaptive_composition=False)
    assert params["_battle_target"] == Point2(150, 150)
    assert not params["_battle_ready"] and params["_battle_withdraw"]
    assert "anti_armor_until" not in s.variables["_battle"]
    s.active_step_id = "attack"
    battle_parameters(s, ctx, adaptive_targeting=False, adaptive_composition=False)
    s.active_step_id = "retreat"
    reduced = replace(ctx.game_state, game_time=250, units=ctx.game_state.units[:3])
    ctx.game_state = reduced
    battle_parameters(s, ctx, adaptive_targeting=False, adaptive_composition=False)
    assert s.variables["_battle"]["required"] >= 12
    config = strategy_macro(MacroConfig(), "sustain_push", reduced, s, adaptive_composition=False)
    assert config.army_target >= s.variables["_battle"]["required"]


def test_full_group_retains_target_selection_and_antiarmor():
    s = runtime()
    ctx = context(s)
    params = battle_parameters(s, ctx)
    center = ctx.game_state.buildings[0].placement.center
    assert center is not None and params["_battle_target"] == center
    assert s.variables["_battle"]["anti_armor_until"] == 420
    config = strategy_macro(MacroConfig(), "sustain_push", ctx.game_state, s)
    assert config.infantry_anti_armor


def test_master_fixed_mode_and_ir_are_unchanged():
    s = runtime()
    s.ir.params["adaptive"] = False
    ctx = context(s)
    original = dict(s.ir.params)
    config = strategy_macro(MacroConfig(), "sustain_push", ctx.game_state, s)
    assert config.production_building_target == 2 and config.army_target == 24
    assert not config.adaptive_training and not config.infantry_anti_armor
    assert battle_parameters(s, ctx, adaptive_targeting=False)["_battle_ready"]
    assert s.ir.params == original and "_battle" not in s.variables


def test_unrelated_strategy_does_not_acquire_experiment_policy():
    s = runtime()
    s.ir.source["strategy_id"] = "worker_rush"
    ctx = context(s)
    config = MacroConfig()
    assert strategy_macro(config, "worker_rush", ctx.game_state, s, adaptive_production=False) is config
    assert battle_parameters(s, ctx, adaptive_battle=False) == ctx.params
