"""Real pipeline, emitted intents and next-frame membership witnesses."""

from dataclasses import replace

import pytest

from game import Point2
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.runtime.test_adaptive_battle import soldier
from tests.support.repair_fixtures import raw, unit


def prepared():
    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    feed(p, port, 11, 8, pos=Point2(140, 140))
    assert p.executor is not None and p.pool is not None and p._last_enriched is not None
    assert p.executor.strategies["main"].active_step_id == "attack"
    world = p._last_enriched
    reserves = tuple(replace(unit(f"r{i}"), pos=Point2(20, 20)) for i in range(8))
    return p, port, replace(world, units=world.units + reserves)


def frame(p, port, world, t):
    port.clear()
    p.on_raw_state(raw(replace(world, seq=int(t * 10), tick=int(t * 10), game_time=t)))
    return p.executor.strategies["main"], list(port.submitted)


def echo(world, intents):
    units = list(world.units)
    for intent in intents:
        if intent.kind not in {"attack", "move"}:
            continue
        order = {
            "ability": "ATTACK" if intent.kind == "attack" else "MOVE",
            "target_tag": None,
            "target_point": {"x": intent.target.x, "y": intent.target.y},
        }
        units = [replace(u, orders=(order,)) if u.unit_ref in intent.unit_refs else u for u in units]
    return replace(world, units=tuple(units))


def test_front_stays_forward_and_arrivals_receive_real_group_attack_next_frame():
    p, port, world = prepared()
    s, intents = frame(p, port, world, 60)
    cohort = [i for i in intents if i.reason == "reinforce_forward"]
    assert {r for i in cohort for r in i.unit_refs} == {f"r{i}" for i in range(8)}
    assert all(i.kind == "attack" and i.target == Point2(140, 140) for i in cohort)
    assert s.active_step_id == "attack"
    assert {f"r{i}" for i in range(8)} <= p.pool.free.keys()
    before_power = s.variables["_battle"]["decision"]["own_power"]
    world = echo(world, intents)
    s, intents = frame(p, port, world, 61)
    assert s.active_step_id == "attack" and len(p.groups.get(p.config.group_id).leased_units) == 8
    assert s.variables["_battle"]["decision"]["own_power"] == before_power
    world = echo(world, intents)
    world = replace(
        world, units=tuple(replace(u, pos=Point2(134, 134)) if u.unit_ref.startswith("r") else u for u in world.units)
    )
    s, intents = frame(p, port, world, 65)
    world = echo(world, intents)
    s, intents = frame(p, port, world, 66)
    assert len(p.groups.get(p.config.group_id).leased_units) == 16
    assert s.variables["_battle"]["decision"]["own_power"] > before_power
    attacks = [i for i in intents if i.kind == "attack" and i.reason != "reinforce_forward"]
    assert {f"r{i}" for i in range(8)} <= {r for i in attacks for r in i.unit_refs}
    assert all(i.target.distance(Point2(160, 160)) < 1 for i in attacks)
    assert not any(i.kind == "move" and any(r.startswith("m") for r in i.unit_refs) for i in intents)


def test_player_takes_one_cohort_member_others_continue():
    p, port, world = prepared()
    _, intents = frame(p, port, world, 60)
    world = echo(world, intents)
    move = ({"ability": "MOVE", "target_tag": None, "target_point": {"x": 90, "y": 90}},)
    world = replace(world, units=tuple(replace(u, orders=move) if u.unit_ref == "r0" else u for u in world.units))
    s, intents = frame(p, port, world, 62)
    assert "r0" in p.pool.user_leased and s.status == "RUNNING"
    assert all("r0" not in i.unit_refs for i in intents)
    world = echo(world, intents)
    world = replace(
        world,
        units=tuple(
            replace(u, pos=Point2(134, 134)) if u.unit_ref.startswith("r") and u.unit_ref != "r0" else u
            for u in world.units
        ),
    )
    _, intents = frame(p, port, world, 65)
    world = echo(world, intents)
    s, intents = frame(p, port, world, 66)
    assert "r0" in p.pool.user_leased and "r0" not in p.groups.get(p.config.group_id).leased_units
    assert {f"r{i}" for i in range(1, 8)} <= {r for i in intents if i.kind == "attack" for r in i.unit_refs}
    assert s.status == "RUNNING"


def test_actual_front_damage_still_retreats_and_recalls_the_cohort():
    p, port, world = prepared()
    _, intents = frame(p, port, world, 60)
    world = echo(world, intents)
    world = replace(world, units=tuple(replace(u, hp=10) if u.unit_ref.startswith("m") else u for u in world.units))
    s, intents = frame(p, port, world, 62)
    assert s.active_step_id == "retreat"
    recall = [i for i in intents if i.reason == "reinforce_recall"]
    assert recall and all(i.kind == "move" for i in recall)
    assert {r for i in recall for r in i.unit_refs} == {f"r{i}" for i in range(8)}


def test_explicit_cancel_does_not_restart_or_send_more_cohort_attacks():
    p, port, world = prepared()
    _, intents = frame(p, port, world, 60)
    world = echo(world, intents)
    p.executor.signal_event("user_cancel", "main")
    for t in (61, 90):
        s, intents = frame(p, port, world, t)
        assert s.status == "DONE" and all(i.kind == "stop" for i in intents)
        if t == 61:
            assert {r for i in intents for r in i.unit_refs} == {f"r{i}" for i in range(8)}
        else:
            assert not intents
        assert not s.variables.get("_reinforcement_batch")


@pytest.mark.parametrize("kind", ["home_threat", "too_few_reserves"])
def test_existing_defense_and_small_reserve_guards_remain(kind):
    p, port, world = prepared()
    if kind == "home_threat":
        world = replace(
            world, units=world.units + tuple(soldier(f"e{i}", owner=1, x=20, y=20, dps=100) for i in range(3))
        )
    else:
        world = replace(world, units=tuple(u for u in world.units if u.unit_ref != "r0"))
    s, intents = frame(p, port, world, 60)
    assert not any(i.reason == "reinforce_forward" for i in intents)
    if kind == "home_threat":
        assert s.variables["_battle"]["decision"]["reason"] == "defend_home"
