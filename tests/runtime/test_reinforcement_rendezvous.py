"""Recruits move as a bounded cohort; only nearby arrivals become front power."""

import json
from dataclasses import replace

import pytest

from game import Point2
from runtime.event_source import EventSnapshot
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.reinforcements import reinforcement_intents
from runtime.unit_pool import UnitPool
from tests.runtime.test_adaptive_battle import decide, runtime, soldier
from tests.support.repair_fixtures import CATALOG, state

HOME, FRONT = Point2(0, 0), Point2(140, 140)


def setup(n=8, *, mixed=False):
    front = [soldier(f"f{i}", x=140, y=140) for i in range(8)]
    reserves = [
        replace(soldier(f"r{i}", x=10, y=10), type_ref="terran/marauder" if mixed and i % 2 else "terran/marine")
        for i in range(n)
    ]
    world = state(t=60, units=[*front, *reserves])
    pool = UnitPool()
    pool.sync_from_state(world.units)
    groups = GroupManager(pool)
    groups.create_group("g", {t: {"min": 0, "target": 60, "max": 60} for t in {u.type_ref for u in world.units}}, front)
    groups.attach_strategy("g", "main")
    s = runtime()
    s.active_step_id = "attack"
    s.variables["_battle"] = {
        "phase": "attack",
        "attack_since": 1,
        "wave": [u.unit_ref for u in front],
        "decision": {"time": 60, "reason": "reinforce_forward", "own_power": 160, "local_enemy_power": 0},
    }
    return s, groups, world


def call(s, groups, world, *, events=None, home=HOME):
    executor = FlowRuntimeExecutor(groups, CATALOG)
    executor.strategies = {s.strategy_instance_id: s}
    return reinforcement_intents(executor, world, home, events)


def tick(s, groups, world, t, *, pos=None):
    units = tuple(replace(u, pos=pos) if pos is not None and u.unit_ref.startswith("r") else u for u in world.units)
    world = replace(world, game_time=t, units=units)
    groups.pool.sync_from_state(world.units)
    groups.refresh_views()
    s.variables["_battle"]["decision"]["time"] = t
    return world


@pytest.mark.parametrize("mixed", [False, True])
def test_batch_goes_to_front_without_leasing_distant_units_or_inflating_power(mixed):
    s, groups, world = setup(20, mixed=mixed)
    actions = call(s, groups, world)
    refs = {r for i in actions for r in i.unit_refs}
    assert len(refs) == 16
    assert refs <= groups.pool.free.keys()
    assert all(i.kind == "attack" and i.target == FRONT and i.reason == "reinforce_forward" for i in actions)
    assert groups.get("g").leased_units == [f"f{i}" for i in range(8)]
    assert s.variables["_battle"]["decision"]["own_power"] == 160
    json.dumps(s.variables, allow_nan=False)


def test_only_arrivals_are_leased_and_added_to_wave_loss_accounting():
    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 65, pos=Point2(134, 134))
    call(s, groups, world)
    assert len(groups.get("g").leased_units) == 16
    assert set(s.variables["_battle"]["wave"]) == set(groups.get("g").leased_units)
    assert not s.variables.get("_reinforcement_batch")


def test_reissue_is_bounded_not_every_frame_and_later_recruits_wait():
    s, groups, world = setup(20)
    first = call(s, groups, world)
    assert first
    assert not call(s, groups, tick(s, groups, world, 62))
    second = call(s, groups, tick(s, groups, world, 65))
    assert {r for i in first for r in i.unit_refs} == {r for i in second for r in i.unit_refs}
    assert len(groups.pool.free) == 20


def test_taken_and_foreign_leased_units_are_never_reclaimed():
    s, groups, world = setup(10)
    call(s, groups, world)
    assert groups.pool.user_takeover("r0")
    groups.create_group("other", {"terran/marine": {"min": 0, "target": 1, "max": 1}}, [groups.pool.free["r1"]])
    world = tick(s, groups, world, 65, pos=Point2(134, 134))
    actions = call(s, groups, world)
    assert all(not {"r0", "r1"}.intersection(i.unit_refs) for i in actions)
    assert "r0" in groups.pool.user_leased and "r1" in groups.pool.flow_leased["other"]
    assert not {"r0", "r1"}.intersection(groups.get("g").leased_units)


@pytest.mark.parametrize(
    "reason,phase", [("local_force_disadvantage", "attack"), ("defend_home", "attack"), ("advantage", "retreat")]
)
def test_threat_or_retreat_recalls_pending_cohort_without_front_in_its_orders(reason, phase):
    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 62)
    s.active_step_id = phase
    s.variables["_battle"]["decision"]["reason"] = reason
    actions = call(s, groups, world)
    assert actions and all(i.kind == "move" and i.target == HOME and i.reason == "reinforce_recall" for i in actions)
    assert all(r.startswith("r") for i in actions for r in i.unit_refs)
    assert not call(s, groups, tick(s, groups, world, 63))
    call(s, groups, tick(s, groups, world, 65, pos=HOME))
    assert not s.variables.get("_reinforcement_batch")


@pytest.mark.parametrize("which", ["front", "cohort"])
def test_front_light_damage_and_cohort_damage_have_distinct_recall_contracts(which):
    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 62)
    events = EventSnapshot(
        seq=62,
        game_time=62,
        frame_events=frozenset(),
        unit_events={"f0" if which == "front" else "r0": frozenset({"took_damage"})},
    )
    actions = call(s, groups, world, events=events)
    if which == "front":
        assert not actions and s.variables["_reinforcement_batch"]["mode"] == "front"
    else:
        assert actions and all(i.kind == "move" and i.target == HOME for i in actions)
        assert s.variables["_reinforcement_batch"]["mode"] == "home"


def test_visible_superior_force_on_cohort_route_recalls_it():
    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 62)
    enemies = tuple(soldier(f"e{i}", owner=1, x=10, y=10, dps=100) for i in range(12))
    actions = call(s, groups, replace(world, units=world.units + enemies))
    assert actions and all(i.kind == "move" and i.target == HOME for i in actions)


@pytest.mark.parametrize("status", ["DONE", "FAILED", "PAUSED"])
def test_finished_or_paused_strategy_stops_only_its_still_free_cohort(status):
    s, groups, world = setup()
    call(s, groups, world)
    s.status = status
    groups.pool.user_takeover("r0")
    actions = call(s, groups, tick(s, groups, world, 62))
    assert actions and all(i.kind == "stop" and i.reason == "reinforce_cancel" for i in actions)
    assert {r for i in actions for r in i.unit_refs} == {f"r{i}" for i in range(1, 8)}
    assert not call(s, groups, tick(s, groups, world, 63))
    assert not s.variables.get("_reinforcement_batch")


@pytest.mark.parametrize(
    "mutation", ["fixed", "other_strategy", "missing_home", "stale_decision", "too_few", "no_front", "low_health"]
)
def test_no_dispatch_when_contract_is_not_satisfied(mutation):
    s, groups, world = setup(7 if mutation == "too_few" else 8)
    home: Point2 | None = HOME
    if mutation == "fixed":
        s.ir.params["adaptive"] = False
    elif mutation == "other_strategy":
        s.ir.source["strategy_id"] = "worker_rush"
    elif mutation == "missing_home":
        home = None
    elif mutation == "stale_decision":
        s.variables["_battle"]["decision"]["time"] = 59
    elif mutation == "no_front":
        groups.pool.release("g")
        groups.refresh_views()
    elif mutation == "low_health":
        world = replace(world, units=tuple(replace(u, hp=10) if u.unit_ref.startswith("f") else u for u in world.units))
    assert not call(s, groups, world, home=home)


def test_timeout_recalls_instead_of_chasing_a_moving_front_forever():
    s, groups, world = setup()
    call(s, groups, world)
    actions = call(s, groups, tick(s, groups, world, 151))
    assert actions and all(i.kind == "move" and i.target == HOME for i in actions)


def test_anchor_is_fixed_until_reached_then_updates_to_the_live_front():
    s, groups, world = setup()
    call(s, groups, world)
    units = tuple(replace(u, pos=Point2(160, 160)) if u.unit_ref.startswith("f") else u for u in world.units)
    world = replace(world, units=units)
    assert not call(s, groups, tick(s, groups, world, 62))
    assert s.variables["_reinforcement_batch"]["target"] == [140, 140]
    actions = call(s, groups, tick(s, groups, world, 65, pos=FRONT))
    assert actions and all(i.target == Point2(160, 160) for i in actions)
    assert len(groups.get("g").leased_units) == 8


def test_two_instances_cannot_dispatch_the_same_free_refs():
    s, groups, world = setup(24)
    other = runtime()
    other.strategy_instance_id = "other"
    other.ir.group_slots[0]["bound_group_id"] = "other"
    other.active_step_id = "attack"
    other.variables = json.loads(json.dumps(s.variables))
    new_front = [soldier(f"o{i}", x=130, y=130) for i in range(8)]
    world = replace(world, units=world.units + tuple(new_front))
    groups.pool.sync_from_state(world.units)
    groups.create_group("other", groups.get("g").composition, new_front)
    groups.attach_strategy("other", "other")
    executor = FlowRuntimeExecutor(groups, CATALOG)
    executor.strategies = {s.strategy_instance_id: s, other.strategy_instance_id: other}
    actions = reinforcement_intents(executor, world, HOME)
    refs = [r for i in actions for r in i.unit_refs]
    assert len(refs) == len(set(refs)) == 24


def test_large_reserve_requests_forward_support_instead_of_withdrawal():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i), x=140, y=140) for i in range(26)]
    decide(s, 318, front)
    d = decide(s, 534.4642857142858, front, reserves=[soldier(f"r{i}") for i in range(24)])
    assert not d["_battle_withdraw"]
    assert s.variables["_battle"]["decision"]["reason"] == "reinforce_forward"


def test_marauder_reserve_also_requests_a_batch():
    s = runtime()
    s.active_step_id = "attack"
    front = [soldier(str(i), x=140, y=140) for i in range(8)]
    decide(s, 1, front)
    reserves = [replace(soldier(f"r{i}"), type_ref="terran/marauder") for i in range(8)]
    assert not decide(s, 50, front, reserves=reserves)["_battle_withdraw"]
    assert s.variables["_battle"]["decision"]["reason"] == "reinforce_forward"


def test_unspecified_maximum_respects_the_existing_target():
    s, groups, world = setup()
    groups.get("g").composition["terran/marine"]["max"] = None
    actions = call(s, groups, world)
    assert sum(len(i.unit_refs) for i in actions) == 8


def test_insufficient_group_room_does_not_dispatch_a_partial_tiny_cohort():
    s, groups, world = setup()
    groups.get("g").composition["terran/marine"].update(target=10, max=10)
    assert not call(s, groups, world)


def test_visible_defensive_buildings_also_protect_the_cohort_route():
    from game import GridPos, Placement
    from game.combat import CombatProfile
    from tests.support.repair_fixtures import building

    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 62)
    defenses = tuple(
        replace(
            building(f"b{i}", "protoss/photon_cannon", owner=1),
            placement=Placement.explicit(GridPos(10, 10), 2),
            combat=CombatProfile(100, 7, 0, 0),
        )
        for i in range(3)
    )
    actions = call(s, groups, replace(world, buildings=defenses))
    assert actions and all(i.kind == "move" and i.target == HOME for i in actions)


def test_small_front_hit_during_an_advantaged_fight_does_not_recall_reinforcements():
    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 62)
    world = replace(world, units=tuple(replace(u, hp=41) if u.unit_ref == "f0" else u for u in world.units))
    s.variables["_battle"]["decision"].update(reason="advantage", own_power=160, local_enemy_power=30)
    event = EventSnapshot(
        seq=62, game_time=62, frame_events=frozenset(), unit_events={"f0": frozenset({"took_damage"})}
    )
    assert not call(s, groups, world, events=event)
    assert s.variables["_reinforcement_batch"]["mode"] == "front"


def test_low_front_health_recalls_even_without_a_fresh_damage_event():
    s, groups, world = setup()
    call(s, groups, world)
    world = tick(s, groups, world, 62)
    world = replace(world, units=tuple(replace(u, hp=10) if u.unit_ref.startswith("f") else u for u in world.units))
    actions = call(s, groups, world)
    assert actions and all(i.kind == "move" and i.target == HOME for i in actions)
