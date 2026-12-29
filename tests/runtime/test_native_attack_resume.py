"""Regress native chase/resume queues captured in 900-second natural games."""

import pytest

from game import Point2
from game.events import Intent
from runtime.user_takeover import UserTakeoverDetector


@pytest.mark.parametrize(
    "goal,position,resume",
    [
        ((142.5, 33.5), (141.78857421875, 36.313232421875), (143.3876953125, 34.006591796875)),
        ((33.5, 138.5), (33.283447265625, 140.711669921875), (34.261474609375, 138.395263671875)),
        ((33.5, 138.5), (38.229248046875, 135.48876953125), (38.224365234375, 135.49365234375)),
        ((33.5, 138.5), (32.9052734375, 143.480224609375), (34.572265625, 138.505126953125)),
        ((33.5, 138.5), (41.43115234375, 116.6826171875), (41.711669921875, 116.6875)),
    ],
)
def test_known_enemy_chase_can_resume_within_original_destination_precision(goal, position, resume):
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(*goal)))
    orders = [
        {"ability": "ATTACK", "target_tag": 99},
        {"ability": "MOVE", "target_point": {"x": resume[0], "y": resume[1]}},
    ]
    assert not detector.check_unit("m", orders, 1, position=Point2(*position), auto_attack_targets=frozenset({"99"}))


def test_native_point_pursuit_prefix_resumes_original_attack_destination():
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    orders = [
        {"ability": "ATTACK", "target_point": {"x": 149.5, "y": 36.5}},
        {"ability": "MOVE", "target_point": {"x": 142.718994140625, "y": 33.459716796875}},
    ]
    assert not detector.check_unit("m", orders, 1, position=Point2(142.779296875, 36.53076171875))
    orders[0] = {"ability": "ATTACK", "target_point": {"x": 180, "y": 80}}
    assert detector.check_unit("m", orders, 2, position=Point2(142.779296875, 36.53076171875))
    orders[0] = {"ability": "ATTACK", "target_point": {"x": 149.5, "y": 36.5}}
    assert detector.check_unit("m", [*orders, {"ability": "STOP"}], 3, position=Point2(142.779296875, 36.53076171875))


@pytest.mark.parametrize(
    "change",
    [
        "unknown",
        "far_destination",
        "no_prefix",
        "unregistered",
        "trailing_stop",
        "trailing_move",
        "far_body_displacement",
    ],
)
def test_chase_resume_does_not_waive_unrelated_player_orders(change):
    detector = UserTakeoverDetector()
    if change != "unregistered":
        detector.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    orders = [
        {"ability": "ATTACK", "target_tag": 99},
        {"ability": "MOVE", "target_point": {"x": 143.3876953125, "y": 34.006591796875}},
    ]
    pos = Point2(141.78857421875, 36.313232421875)
    if change == "far_destination":
        orders[1] = {"ability": "MOVE", "target_point": {"x": 146, "y": 33.5}}
    if change == "far_body_displacement":
        pos = Point2(160, 40)
        orders[1] = {"ability": "MOVE", "target_point": {"x": 163, "y": 40}}
    if change == "no_prefix":
        orders = orders[1:]
    if change == "trailing_stop":
        orders.append({"ability": "STOP"})
    if change == "trailing_move":
        orders.append({"ability": "MOVE", "target_point": {"x": 80, "y": 80}})
    targets = frozenset() if change == "unknown" else frozenset({"99"})
    assert detector.check_unit("m", orders, 1, position=pos, auto_attack_targets=targets)


def test_long_known_chase_returns_to_our_destination_not_an_arbitrary_player_destination():
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    orders = [
        {"ability": "ATTACK", "target_tag": 99},
        {"ability": "MOVE", "target_point": {"x": 142.5, "y": 33.5}},
    ]
    assert not detector.check_unit("m", orders, 1, position=Point2(100, 100), auto_attack_targets=frozenset({"99"}))
    orders[1] = {"ability": "MOVE", "target_point": {"x": 80, "y": 80}}
    assert detector.check_unit("m", orders, 2, position=Point2(100, 100), auto_attack_targets=frozenset({"99"}))
