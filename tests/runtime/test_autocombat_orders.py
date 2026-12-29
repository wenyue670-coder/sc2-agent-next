"""Native SC2 suborders must not cancel a strategy's own attack-move."""

import pytest

from game import Point2
from game.events import Intent
from runtime.user_takeover import UserTakeoverDetector


def order(ability, *, point=None, tag=None):
    return {"ability": ability, "target_point": point, "target_tag": tag}


def detector():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    return d


def test_native_enemy_suborder_with_our_queued_destination_is_explained():
    d = detector()
    orders = [order("ATTACK", tag=4363911169), order("ATTACK", point={"x": 142.5, "y": 33.5})]
    assert not d.check_unit("m", orders, 1, position=Point2(138, 53), auto_attack_targets=frozenset({"4363911169"}))


@pytest.mark.parametrize(
    "change",
    [
        "unregistered",
        "unknown_enemy",
        "different_destination",
        "no_destination",
        "targetless_destination",
        "move",
        "stop",
    ],
)
def test_autocombat_exception_does_not_hide_player_control(change):
    d = detector() if change != "unregistered" else UserTakeoverDetector()
    point = {"x": 110, "y": 40} if change == "different_destination" else {"x": 142.5, "y": 33.5}
    orders = [order("ATTACK", tag=4363911169)]
    if change != "no_destination":
        orders.append(order("ATTACK", point=None if change == "targetless_destination" else point))
    if change == "move":
        orders.append(order("MOVE", point={"x": 80, "y": 80}))
    if change == "stop":
        orders.append(order("STOP"))
    targets = frozenset() if change == "unknown_enemy" else frozenset({"4363911169"})
    assert d.check_unit("m", orders, 1, position=Point2(138, 53), auto_attack_targets=targets)


def test_local_body_displacement_is_bounded_and_other_orders_still_checked():
    d = detector()
    pos = Point2(144.2578125, 31.232177734375)
    near = order("MOVE", point={"x": 144.51513671875, "y": 31.484619140625})
    assert not d.check_unit("m", [near], 1, position=pos)
    assert d.check_unit("m", [near, order("STOP")], 2, position=pos)
    assert d.check_unit("m", [order("MOVE", point={"x": 148.5, "y": 31.5})], 3, position=pos)
    assert UserTakeoverDetector().check_unit("m", [near], 1, position=pos)


@pytest.mark.parametrize("target_kind", ["unit", "building", "far_enemy", "friendly"])
def test_takeover_wiring_supplies_current_enemy_context(target_kind):
    from dataclasses import replace

    from runtime.group_manager import GroupManager
    from runtime.takeover import TakeoverLedger, apply_takeovers
    from runtime.unit_pool import UnitPool
    from tests.support.repair_fixtures import building, unit

    orders = (order("ATTACK", tag=99), order("ATTACK", point={"x": 142.5, "y": 33.5}))
    marine = replace(unit("m", orders=orders), pos=Point2(12, 12))
    enemy = replace(
        unit("99", owner=0 if target_kind == "friendly" else 1),
        pos=Point2(14, 12) if target_kind != "far_enemy" else Point2(100, 100),
    )
    hostile_buildings = [building("99", "zerg/hatchery", owner=1)] if target_kind == "building" else []
    current = [marine] if target_kind == "building" else [marine, enemy]
    pool = UnitPool()
    pool.sync_from_state(current)
    groups = GroupManager(pool)
    groups.create_group("g", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, [marine])
    taken = apply_takeovers(
        units=iter(current),
        detector=detector(),
        groups=groups,
        pool=pool,
        ledger=TakeoverLedger(),
        game_time=1,
        enemy_buildings=hostile_buildings,
    )
    assert ("m" in taken) == (target_kind == "friendly")


def test_native_point_suborder_can_use_supplied_enemy_points_and_needs_our_destination():
    d = detector()
    point = Point2(136.917724609375, 49.80859375)
    orders = [order("ATTACK", point={"x": point.x, "y": point.y}), order("ATTACK", point={"x": 142.5, "y": 33.5})]
    assert not d.check_unit("m", orders, 1, auto_attack_points=(point,))
    assert d.check_unit("m", orders, 2, auto_attack_points=())
    assert d.check_unit("m", orders, 3, auto_attack_points=(Point2(100, 100),))
    assert d.check_unit("m", orders[:1], 4, auto_attack_points=(point,))


def test_enemy_observation_grace_is_bounded_and_clear_forgets_it():
    d = detector()
    point = Point2(136, 50)
    assert d.observe_hostiles([("enemy", point)], 10) == [("enemy", point)]
    assert d.observe_hostiles([], 10.2) == [("enemy", point)]
    assert d.observe_hostiles([], 11.1) == []
    assert "enemy" in d.known_hostile_refs()
    assert not d.recent_hostile_refs(11.1)
    assert d.observe_hostiles([], 71) == []
    d.observe_hostiles([("enemy", point)], 12)
    d.clear()
    assert d.observe_hostiles([], 12.1) == []


def test_attack_endpoint_can_snap_around_a_townhall_without_widening_move():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(33.5, 138.5)))
    queued = order("ATTACK", point={"x": 35.222900390625, "y": 136.64453125})
    assert not d.check_unit(
        "m", [order("ATTACK", tag=4357095426), queued], 1, auto_attack_targets=frozenset({"4357095426"})
    )
    assert d.check_unit("m", [order("ATTACK", point={"x": 39, "y": 138.5})], 2)
    mover = UserTakeoverDetector()
    mover.register_intent(Intent(kind="move", unit_refs=("m",), target=Point2(33.5, 138.5)))
    assert mover.check_unit("m", [order("MOVE", point={"x": 36.5, "y": 138.5})], 1)


def test_known_enemy_identity_survives_a_fog_gap_without_inventing_current_position():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(33.5, 138.5)))
    assert d.observe_hostiles([("4364697607", Point2(37.5, 128.8))], 283.2)
    memory = d.observe_hostiles([], 295.7)
    assert not memory and not d.recent_hostile_refs(295.7)
    assert "4364697607" in d.known_hostile_refs()
    orders = [order("ATTACK", tag=4364697607), order("ATTACK", point={"x": 33.5, "y": 138.5})]
    assert not d.check_unit("m", orders, 295.7, auto_attack_targets=d.known_hostile_refs())
    assert not d.observe_hostiles([], 344)


def test_native_attack_completion_move_is_local_and_needs_a_known_hostile():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    orders = [order("ATTACK", tag=4359192577), order("MOVE", point={"x": 142.49951171875, "y": 33.872314453125})]
    pos = Point2(142.7763671875, 33.85888671875)
    assert not d.check_unit("m", orders, 1, position=pos, auto_attack_targets=frozenset({"4359192577"}))
    assert d.check_unit("m", orders, 2, position=pos)
    orders[1] = order("MOVE", point={"x": 146, "y": 33.5})
    assert d.check_unit("m", orders, 3, position=pos, auto_attack_targets=frozenset({"4359192577"}))


def test_native_short_displacement_uses_snap_precision_but_not_a_global_move_whitelist():
    d = detector()
    pos = Point2(32.878662109375, 125.47900390625)
    native = order("MOVE", point={"x": 33.548828125, "y": 126.108154296875})
    assert not d.check_unit("m", [native], 1, position=pos)
    assert d.check_unit("m", [order("MOVE", point={"x": pos.x + 2.6, "y": pos.y})], 2, position=pos)
    assert d.check_unit("m", [native, order("STOP")], 3, position=pos)
    assert UserTakeoverDetector().check_unit("m", [native], 1, position=pos)


def test_native_local_attack_prefix_in_fog_keeps_our_original_destination():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(33.5, 138.5)))
    orders = [
        order("ATTACK", point={"x": 39.062255859375, "y": 122.099853515625}),
        order("ATTACK", point={"x": 33.5, "y": 138.5}),
    ]
    pos = Point2(38.019775390625, 116.6435546875)
    assert not d.check_unit("m", orders, 1, position=pos)
    assert d.check_unit("m", orders[:1], 2, position=pos)
    orders[0] = order("ATTACK", point={"x": 70, "y": 120})
    assert d.check_unit("m", orders, 3, position=pos)
    orders[0] = order("ATTACK", point={"x": 39.0, "y": 122.0})
    assert d.check_unit("m", [*orders, order("STOP")], 4, position=pos)


def test_native_navigation_waypoint_keeps_the_original_attack_route():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(123.5, 32.5)))
    orders = [order("MOVE", point={"x": 136.375, "y": 46.625}), order("ATTACK", point={"x": 123.5, "y": 32.5})]
    pos = Point2(141.927001953125, 40.428466796875)
    assert not d.check_unit("m", orders, 1, position=pos)
    assert d.check_unit("m", orders[:1], 2, position=pos)
    assert d.check_unit("m", [*orders, order("STOP")], 3, position=pos)
    orders[0] = order("MOVE", point={"x": 100, "y": 90})
    assert d.check_unit("m", orders, 4, position=pos)


def test_player_queued_move_after_our_route_is_not_a_native_prefix():
    d = UserTakeoverDetector()
    d.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(123.5, 32.5)))
    ours = order("ATTACK", point={"x": 123.5, "y": 32.5})
    next_move = order("MOVE", point={"x": 136.375, "y": 46.625})
    pos = Point2(141.927001953125, 40.428466796875)
    assert d.check_unit("m", [ours, next_move], 1, position=pos)
    assert not d.check_unit("m", [next_move, ours], 2, position=pos)


def test_visible_enemy_pursuit_is_not_rejected_at_an_arbitrary_distance():
    d = detector()
    orders = [order("ATTACK", tag=4366532610), order("ATTACK", point={"x": 142.5, "y": 33.5})]
    d.observe_hostiles([("4366532610", Point2(139.605224609375, 38.622802734375))], 336.6)
    assert not d.check_unit(
        "m",
        orders,
        336.6,
        position=Point2(135.82861328125, 50.146240234375),
        auto_attack_targets=d.known_hostile_refs(),
    )
    d.observe_hostiles([], 400, non_hostile_refs=["4366532610"])
    assert d.check_unit("m", orders, 400, auto_attack_targets=d.known_hostile_refs())


def test_hostile_identity_history_is_bounded_and_clear_resets_it():
    d = detector()
    d.observe_hostiles([(str(i), Point2(1, 1)) for i in range(2049)], 1)
    assert len(d.known_hostile_refs()) == 2048 and "0" not in d.known_hostile_refs()
    d.clear()
    assert not d.known_hostile_refs()
