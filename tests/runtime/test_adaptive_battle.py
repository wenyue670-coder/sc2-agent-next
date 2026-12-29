"""Synthetic battle facts test decisions, not invented native combat results."""

import json
from dataclasses import replace

import pytest

from core.strategy_policy import strategy_macro
from flow.atoms import EvaluationContext
from flow.compiler import compile_strategy
from flow.sustain_push import SUSTAIN_PUSH
from game import GridPos, Placement, Point2
from game.combat import CombatProfile
from runtime.battle_decisions import battle_parameters
from runtime.battle_strength import effective_power
from runtime.infantry_production import infantry_slots
from runtime.macro import MacroConfig, plan_macro
from runtime.strategy_state import StrategyRuntimeState
from tests.support.repair_fixtures import CATALOG, building, state, unit


class Regions:
    def group_center(self, units):
        return (
            Point2(sum(u.pos.x for u in units) / len(units), sum(u.pos.y for u in units) / len(units))
            if units
            else None
        )

    def region_center(self, name):
        return {"main_base": Point2(0, 0), "enemy_base": Point2(150, 150)}.get(name)


def soldier(ref, *, owner=0, x=0, y=0, hp=45, dps=10, reach=5):
    return replace(unit(ref, owner=owner, hp=hp), pos=Point2(x, y), combat=CombatProfile(dps, reach, dps, reach))


def runtime():
    ir = compile_strategy(SUSTAIN_PUSH, bindings={"main": "g"})
    return StrategyRuntimeState("main", ir, "regroup")


def decide(s, t, front, enemies=(), structures=(), reserves=()):
    gs = state(t=t, units=[*front, *enemies, *reserves], buildings=structures)
    ctx = EvaluationContext(
        gs, groups={"main": [u.unit_ref for u in front]}, params=s.ir.params, catalog=CATALOG, tactical=Regions()
    )
    return battle_parameters(s, ctx)


def test_unknown_is_a_probe_not_a_claim_of_advantage_or_current_enemy_position():
    s = runtime()
    decision = decide(s, 0, [soldier(str(i)) for i in range(8)])
    assert decision["_battle_ready"]
    assert s.variables["_battle"]["decision"]["knowledge"] == "unseen"
    assert s.variables["_battle"]["decision"]["reason"] == "probe_unseen"
    assert s.ir.params == {"min_marines": 8, "adaptive": True}


def test_visible_superior_force_blocks_departure_and_causes_early_withdrawal():
    s = runtime()
    front = [soldier(str(i), x=140, y=140) for i in range(8)]
    enemies = [soldier(f"e{i}", owner=1, x=148, y=148, hp=45, dps=60) for i in range(12)]
    assert not decide(s, 10, front, enemies)["_battle_ready"]
    s.active_step_id = "attack"
    assert decide(s, 11, front, enemies)["_battle_withdraw"]
    assert s.variables["_battle"]["decision"]["reason"] == "local_force_disadvantage"


def test_far_reserves_do_not_count_as_front_line_power():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier("front", x=140, y=140)]
    enemies = [soldier(f"e{i}", owner=1, x=148, y=148, dps=30) for i in range(4)]
    reserves = [soldier(f"r{i}") for i in range(40)]
    d = decide(s, 10, front, enemies, reserves=reserves)
    assert d["_battle_withdraw"]
    assert s.variables["_battle"]["decision"]["own_power"] < 30


def test_loss_feedback_changes_next_wave_and_is_scoped_to_the_strategy():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i)) for i in range(8)]
    decide(s, 10, front)
    s.active_step_id = "retreat"
    decide(s, 30, front[:3])
    s.active_step_id = "regroup"
    too_small = decide(s, 50, front)
    assert not too_small["_battle_ready"] and too_small["_battle_required"] >= 12
    enough = decide(s, 51, [soldier(str(i)) for i in range(12)])
    assert enough["_battle_ready"]
    assert s.variables["_battle"]["decision"]["failed_waves"] == 1
    assert decide(runtime(), 50, front)["_battle_required"] == 8


def test_fog_does_not_become_a_kill_and_stale_positions_expire():
    s = runtime()
    enemy = soldier("e", owner=1, x=150, y=150, dps=100)
    front = [soldier(str(i)) for i in range(8)]
    decide(s, 1, front, [enemy])
    decide(s, 5, front)
    assert "e" in s.variables["_battle"]["observed"]
    assert s.variables["_battle"]["decision"]["failed_waves"] == 0
    assert s.variables["_battle"]["decision"]["knowledge"] == "memory"
    decide(s, 22, front)
    assert not s.variables["_battle"]["observed"]
    assert s.variables["_battle"]["decision"]["knowledge"] == "unseen"


def test_undefended_observed_economy_is_preferred_to_a_defended_target():
    s = runtime()
    front = [soldier(str(i)) for i in range(8)]
    main = replace(building("main", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(148, 148), 5))
    expansion = replace(
        building("expansion", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(100, 20), 5)
    )
    defenders = [soldier(f"e{i}", owner=1, x=150, y=150, dps=30) for i in range(10)]
    d = decide(s, 10, front, defenders, [main, expansion])
    assert d["_battle_target"].distance(expansion.placement.center) < 1


def test_attack_requests_forward_support_after_clearing_the_local_fight():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i), x=140, y=140) for i in range(8)]
    decide(s, 1, front)
    d = decide(s, 50, front, reserves=[soldier(f"r{i}") for i in range(8)])
    assert not d["_battle_withdraw"]
    assert s.variables["_battle"]["decision"]["reason"] == "reinforce_forward"


def test_home_pressure_changes_the_objective():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i), x=100, y=100) for i in range(8)]
    decide(s, 1, front)
    d = decide(s, 2, front, [soldier(f"e{i}", owner=1, x=5, y=5, dps=30) for i in range(3)])
    assert d["_battle_target"] == Point2(0, 0)


def test_weapon_profile_uses_health_shields_range_and_actual_ground_damage():
    full = soldier("m")
    assert effective_power(replace(full, hp=10), CATALOG) < effective_power(full, CATALOG)
    shielded = replace(full, combat=replace(full.combat, shields=40))
    assert effective_power(shielded, CATALOG) > effective_power(full, CATALOG)
    anti_air_only = replace(full, combat=CombatProfile(0, 0, 100, 10))
    assert effective_power(anti_air_only, CATALOG) == 0
    assert effective_power(replace(full, type_ref="unknown/new_unit", combat=None), CATALOG) > 0


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1])
def test_invalid_weapon_values_are_rejected(bad):
    with pytest.raises(ValueError):
        CombatProfile(bad, 1, 1, 1)


def test_idle_capacity_and_observed_queue_do_not_overbook_the_army_target():
    bars = [
        building("a", "terran/barracks"),
        building("b", "terran/barracks"),
        building("c", "terran/barracks", queue=("BARRACKSTRAIN_MARINE",)),
    ]
    assert [b.building_ref for b in infantry_slots(bars, 9, 10)] == []
    assert len(infantry_slots(bars, 7, 10)) == 2


def test_mineral_float_and_failed_wave_expand_production_with_unified_budget():
    s = runtime()
    s.variables["_battle"] = {"required": 28, "failed_waves": 2}
    gs = state(
        t=240,
        minerals=1600,
        gas=0,
        cap=100,
        units=[replace(unit(f"w{i}", "terran/scv"), pos=Point2(10, 10)) for i in range(20)],
        buildings=[
            building("cc", "terran/command_center"),
            building("dep", "terran/supply_depot"),
            *[building(f"b{i}", "terran/barracks") for i in range(4)],
        ],
    )
    config = strategy_macro(MacroConfig(worker_target=20), "sustain_push", gs, s)
    assert config.production_building_target >= 5 and config.army_target >= 36
    intents = plan_macro(gs, CATALOG, config)
    assert sum(i.kind == "train" and i.type_ref == "terran/marine" for i in intents) == 4
    assert any(i.type_ref == "terran/barracks" and i.kind == "build" for i in intents)
    assert len({i.unit_refs[0] for i in intents}) == len(intents)
    assert sum(CATALOG.resolve(i.type_ref).costs["minerals"] for i in intents if i.type_ref) <= 1600


def test_fixed_control_and_unrelated_strategies_remain_available():
    s = runtime()
    s.ir.params["adaptive"] = False
    gs = state(t=240, minerals=5000)
    config = strategy_macro(MacroConfig(), "sustain_push", gs, s)
    assert config.production_building_target == 2 and config.army_target == 24 and not config.adaptive_training
    original = MacroConfig()
    assert strategy_macro(original, "worker_rush", gs, s) is original
    assert decide(s, 10, [soldier(str(i)) for i in range(8)])["_battle_ready"]
    assert "_battle" not in s.variables


def test_decision_explanation_is_json_serializable():
    s = runtime()
    decide(s, 1, [soldier(str(i)) for i in range(8)])
    assert "probe_unseen" in json.dumps(s.variables)


def test_home_defense_is_not_a_permanent_target_after_threat_expires():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i), x=100, y=100) for i in range(8)]
    decide(s, 1, front, [soldier(f"e{i}", owner=1, x=5, y=5, dps=30) for i in range(3)])
    d = decide(s, 22, front)
    assert d["_battle_target"] == Point2(150, 150)


def test_pipeline_actually_consumes_strength_decision_instead_of_only_logging_it():
    from tests.core.test_sustain_cycle import feed, pipeline, rally
    from tests.support.repair_fixtures import raw

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    point = rally(p)
    gs = p._last_enriched
    assert gs is not None
    units = [replace(u, pos=point) if u.type_ref == "terran/marine" else u for u in gs.units]
    units += [soldier(f"e{i}", owner=1, x=158, y=158, dps=60) for i in range(12)]
    port.clear()
    p.on_raw_state(raw(replace(gs, seq=10, tick=10, game_time=10, units=tuple(units))))
    assert p.executor is not None
    assert p.executor.strategies["main"].active_step_id == "regroup"
    assert not any(i.kind == "attack" and i.target.distance(Point2(160, 160)) < 1 for i in port.submitted)


def test_failed_wave_memory_is_included_in_reload_rollback():
    from runtime.reload_snapshot import ReloadSnapshot
    from tests.core.test_sustain_cycle import feed, pipeline

    p, port = pipeline(adaptive=True)
    feed(p, port, 1, 8)
    assert p.executor is not None and p.groups is not None
    current = p.executor.strategies["main"]
    current.variables["_battle"]["required"] = 20
    snapshot = ReloadSnapshot.capture(p.groups, p.executor)
    current.variables["_battle"]["required"] = 40
    snapshot.restore(p.groups, p.executor)
    assert p.executor.strategies["main"].variables["_battle"]["required"] == 20


def test_adaptive_pipeline_obeys_explicit_cancel_and_does_not_restart():
    from tests.core.test_sustain_cycle import feed, pipeline

    p, port = pipeline(adaptive=True)
    feed(p, port, 1, 8)
    assert p.executor is not None
    p.executor.signal_event("user_cancel", "main")
    s, _ = feed(p, port, 2, 8)
    assert s.status == "DONE"
    s, intents = feed(p, port, 100, 40)
    assert s.status == "DONE" and not any(i.kind == "attack" for i in intents)


def test_observed_ground_armor_enables_a_counter_composition_with_bounded_memory():
    s = runtime()
    roaches = [replace(soldier(f"r{i}", owner=1, x=150, y=150), type_ref="zerg/roach") for i in range(2)]
    decide(s, 100, [soldier(str(i)) for i in range(8)], roaches)
    gs = state(t=110)
    config = strategy_macro(MacroConfig(), "sustain_push", gs, s)
    assert config.infantry_anti_armor
    assert s.variables["_battle"]["decision"]["composition"] == "marine_marauder"
    assert not strategy_macro(MacroConfig(), "sustain_push", state(t=281), s).infantry_anti_armor


def test_armored_air_does_not_request_ground_only_marauders():
    s = runtime()
    carriers = [replace(soldier(f"a{i}", owner=1, x=150, y=150), type_ref="protoss/carrier") for i in range(2)]
    decide(s, 100, [soldier(str(i)) for i in range(8)], carriers)
    assert not strategy_macro(MacroConfig(), "sustain_push", state(t=110), s).infantry_anti_armor


def mixed_world(*, bound=True, lab_progress=1.0, minerals=500, gas=100):
    bar = building("bar", "terran/barracks")
    if bound:
        bar = replace(bar, production={"queue": (), "addon_ref": "lab"})
    return state(
        t=240,
        minerals=minerals,
        gas=gas,
        cap=100,
        buildings=[
            building("cc", "terran/command_center"),
            building("dep", "terran/supply_depot"),
            bar,
            building("bar2", "terran/barracks"),
            building("lab", "terran/barracks_tech_lab", progress=lab_progress),
        ],
    )


@pytest.mark.parametrize("bound,progress,expected", [(True, 1.0, True), (False, 1.0, False), (True, 0.5, False)])
def test_marauder_requires_its_actual_ready_addon_parent(bound, progress, expected):
    gs = mixed_world(bound=bound, lab_progress=progress)
    intents = plan_macro(
        gs,
        CATALOG,
        MacroConfig(
            worker_target=0, army_target=20, mineral_only=True, adaptive_training=True, infantry_anti_armor=True
        ),
    )
    assert any(i.type_ref == "terran/marauder" and i.kind == "train" for i in intents) == expected
    assert len({i.unit_refs[0] for i in intents}) == len(intents)


def test_a_marauder_that_cannot_be_afforded_does_not_stall_marine_production():
    gs = mixed_world(minerals=50, gas=100)
    intents = plan_macro(
        gs,
        CATALOG,
        MacroConfig(
            worker_target=0, army_target=20, mineral_only=True, adaptive_training=True, infantry_anti_armor=True
        ),
    )
    assert any(i.kind == "train" and i.type_ref == "terran/marine" for i in intents)
    assert not any(i.type_ref == "terran/marauder" for i in intents)


def test_authoritative_refinery_assignment_does_not_steal_more_mineral_workers_during_returns():
    gs = mixed_world()
    refinery = replace(building("gas", "terran/refinery"), assigned_harvesters=3)
    worker = unit("miner", "terran/scv", orders=({"ability": "HARVEST_GATHER", "target_tag": "mineral"},))
    gs = replace(gs, units=(worker,), buildings=(*gs.buildings, refinery))
    intents = plan_macro(
        gs,
        CATALOG,
        MacroConfig(
            worker_target=1, army_target=0, mineral_only=True, adaptive_training=True, infantry_anti_armor=True
        ),
    )
    assert not any(i.reason == "adaptive_gas" for i in intents)


def test_marauders_join_the_same_attack_and_cancellation_contract():
    from tests.core.test_sustain_cycle import feed, pipeline, rally
    from tests.support.repair_fixtures import raw

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    point = rally(p)
    gs = p._last_enriched
    assert gs is not None
    troops = [replace(u, pos=point) if u.type_ref == "terran/marine" else u for u in gs.units]
    troops += [replace(soldier(f"ma{i}"), type_ref="terran/marauder", pos=point) for i in range(2)]
    for tick in (10, 11):
        port.clear()
        p.on_raw_state(raw(replace(gs, game_time=tick, seq=tick, tick=tick, units=tuple(troops))))
    attacks = [i for i in port.submitted if i.kind == "attack"]
    assert {i.type_ref for i in attacks} == {"terran/marine", "terran/marauder"}
    assert {"ma0", "ma1"} <= {r for i in attacks for r in i.unit_refs}


def test_clean_disadvantage_withdrawal_increases_the_next_wave_without_claiming_casualties():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i), x=140, y=140) for i in range(8)]
    enemies = [soldier(f"e{i}", owner=1, x=145, y=145, dps=40) for i in range(10)]
    assert decide(s, 1, front, enemies)["_battle_withdraw"]
    s.active_step_id = "retreat"
    d = decide(s, 2, front, enemies)
    assert d["_battle_required"] > 8
    assert s.variables["_battle"]["decision"]["failed_waves"] == 0
    assert s.variables["_battle"]["decision"]["outmatched_waves"] == 1
