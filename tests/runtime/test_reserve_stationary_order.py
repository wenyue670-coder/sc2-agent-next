"""A precisely stationary, uncommanded free recruit remains available for regroup."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from game import Point2
from game.events import Intent
from runtime.group_manager import GroupManager
from runtime.takeover import TakeoverLedger, apply_takeovers
from runtime.unit_pool import UnitPool
from runtime.user_takeover import UserTakeoverDetector
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.support.repair_fixtures import raw, unit


def move(x=30, y=30):
    return {"ability": "MOVE", "target_point": {"x": x, "y": y}, "target_tag": None}


def apply(u, *, owner_pool="free", registered=False):
    pool = UnitPool()
    pool.sync_from_state([u])
    groups = GroupManager(pool)
    if owner_pool == "flow":
        groups.create_group("g", {u.type_ref: {"min": 0, "target": 1, "max": 1}}, [u])
        groups.attach_strategy("g", "main")
    elif owner_pool == "user":
        pool.user_takeover(u.unit_ref)
    detector = UserTakeoverDetector()
    if registered:
        detector.register_intent(Intent("move", target=Point2(100, 100), unit_refs=(u.unit_ref,)))
    callbacks: list[str] = []
    taken = apply_takeovers(
        units=[u],
        detector=detector,
        groups=groups,
        pool=pool,
        ledger=TakeoverLedger(),
        game_time=1,
        on_group_taken=callbacks.append,
    )
    return pool, taken, callbacks


@pytest.mark.parametrize("type_ref", ["terran/marine", "terran/marauder"])
def test_free_uncommanded_infantry_exact_self_move_is_not_taken(type_ref):
    u = replace(unit("r", type_ref, orders=(move(),)), pos=Point2(30, 30))
    pool, taken, _ = apply(u)
    assert not taken and "r" in pool.free and not pool.user_leased


@pytest.mark.parametrize("offset", [1 / 4096, 0.1, 2.5, 5.221252692, 50])
def test_any_actual_move_is_still_taken_without_increasing_tolerance(offset):
    u = replace(unit("r", orders=(move(30 + offset, 30),)), pos=Point2(30, 30))
    pool, taken, _ = apply(u)
    assert taken == ["r"] and "r" in pool.user_leased


@pytest.mark.parametrize(
    "orders",
    [
        ({"ability": "STOP"},),
        ({"ability": "HOLDPOSITION"},),
        ({"ability": "ATTACK", "target_tag": 7},),
        (move(), {"ability": "STOP"}),
        ({"ability": "ATTACK", "target_tag": 7}, move()),
        ({"ability": "MOVE", "target": "(30,30)"},),
        ({"ability": "MOVE", "target_point": {"x": 30, "y": 30}, "target_tag": 7},),
    ],
)
def test_explicit_stops_attacks_mixed_queues_and_ambiguous_targets_remain_taken(orders):
    u = replace(unit("r", orders=orders), pos=Point2(30, 30))
    pool, taken, _ = apply(u)
    assert taken == ["r"] and "r" in pool.user_leased


@pytest.mark.parametrize("point", [(True, 30), ("30", 30), (float("nan"), 30), (float("inf"), 30)])
def test_invalid_coordinate_payload_is_not_given_a_stationary_exemption(point):
    u = replace(unit("r", orders=(move(*point),)), pos=Point2(30, 30))
    pool, taken, _ = apply(u)
    assert taken == ["r"] and "r" in pool.user_leased


@pytest.mark.parametrize("type_ref", ["terran/scv", "protoss/zealot"])
def test_worker_and_other_unit_types_keep_their_existing_rules(type_ref):
    u = replace(unit("r", type_ref, orders=(move(),)), pos=Point2(30, 30))
    pool, taken, _ = apply(u)
    assert taken == ["r"] and "r" in pool.user_leased


@pytest.mark.parametrize("owner_pool", ["flow", "user"])
def test_already_controlled_units_do_not_receive_the_free_reserve_exemption(owner_pool):
    u = replace(unit("r", orders=(move(),)), pos=Point2(30, 30))
    pool, taken, callbacks = apply(u, owner_pool=owner_pool)
    assert taken == ["r"] and "r" in pool.user_leased
    assert callbacks == (["main"] if owner_pool == "flow" else [])


def test_a_registered_destination_cannot_be_overridden_by_self_move():
    u = replace(unit("r", orders=(move(),)), pos=Point2(30, 30))
    pool, taken, _ = apply(u, registered=True)
    assert taken == ["r"] and "r" in pool.user_leased


def test_detector_default_does_not_relax_unregistered_moves():
    d = UserTakeoverDetector()
    assert d.check_unit("r", [move()], 1, position=Point2(30, 30))


def test_all_recorded_infantry_orders_keep_nonzero_and_mixed_cases_conservative():
    fixture = json.loads((Path(__file__).parents[1] / "fixtures/reserve_stationary_orders.json").read_text("utf-8"))
    allowed = protected = 0
    for row in fixture["records"]:
        data = row["unit"]
        u = replace(unit(data["ref"], data["type"], orders=tuple(data["orders"])), pos=Point2(*data["pos"]))
        pool, taken, _ = apply(u)
        if row["kind"] == "single_exact_self_move":
            assert not taken and u.unit_ref in pool.free, row["t"]
            allowed += 1
        else:
            assert taken == [u.unit_ref] and u.unit_ref in pool.user_leased
            protected += 1
    assert (allowed, protected) == (110, 4)


def test_recruits_can_join_next_wave_but_actual_player_move_remains_protected():
    p, port = pipeline(macro=False)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    feed(p, port, 11, 8, pos=rally(p))
    assert p._last_enriched is not None
    base = p._last_enriched
    at = rally(p)
    reserves = tuple(replace(unit(f"m{i}", orders=(move(at.x, at.y),)), pos=at) for i in range(8, 16))
    player = replace(unit("player", orders=(move(90, 90),)), pos=at)
    current = replace(base, seq=12, tick=12, game_time=12, units=(*base.units, *reserves, player))
    p.on_raw_state(raw(current))
    assert p.pool is not None and p.executor is not None
    assert {u.unit_ref for u in reserves} <= p.pool.free.keys()
    assert "player" in p.pool.user_leased
    assert all(not any(u.unit_ref in i.unit_refs for i in port.submitted) for u in reserves)
    survivors = tuple(u for u in current.units if u.unit_ref not in {f"m{i}" for i in range(8)})
    attack_refs: set[str] = set()
    for t in range(20, 33):
        port.clear()
        p.on_raw_state(raw(replace(current, seq=t, tick=t, game_time=t, units=survivors)))
        assert "player" in p.pool.user_leased
        for i in port.submitted:
            assert "player" not in i.unit_refs
            if i.kind == "attack" and p.executor.strategies["main"].active_step_id == "attack":
                attack_refs.update(i.unit_refs)
            # Once a recruit is commanded, echo that order on its next observation.
            # The self-MOVE fixture applies while waiting, not instead of our attack.
            abilities = {"attack": "ATTACK", "move": "MOVE", "hold_position": "HOLDPOSITION"}
            if i.kind in abilities:
                observed_order: dict[str, object] = {"ability": abilities[i.kind], "target_tag": None}
                if isinstance(i.target, Point2):
                    observed_order["target_point"] = {"x": i.target.x, "y": i.target.y}
                survivors = tuple(
                    replace(u, orders=(observed_order,)) if u.unit_ref in i.unit_refs else u for u in survivors
                )
    assert attack_refs == {u.unit_ref for u in reserves}
    p.executor.signal_event("user_cancel", "main")
    for t in (33, 60):
        port.clear()
        p.on_raw_state(raw(replace(current, seq=t, tick=t, game_time=t, units=survivors)))
        assert p.executor.strategies["main"].status == "DONE"
        assert not any(i.kind in {"attack", "move"} for i in port.submitted)
