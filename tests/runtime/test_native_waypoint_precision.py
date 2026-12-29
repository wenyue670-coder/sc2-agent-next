"""A recorded near-radius native waypoint; unrelated/player overrides stay detectable."""

import json
import math
from copy import deepcopy
from pathlib import Path

import pytest

from game import Point2
from game.events import Intent
from runtime.user_takeover import UserTakeoverDetector

CASES = json.loads((Path(__file__).parents[1] / "fixtures/native_waypoint_precision.json").read_text("utf-8"))["cases"]


def replay(case):
    raw = deepcopy(case["context"])
    unit = raw["affected"][0]
    ref = unit["ref"]
    detector = UserTakeoverDetector()
    for expected in raw["expectations"][ref]:
        detector.register_intent(Intent(kind="attack", unit_refs=(ref,), target=Point2(*expected["target"][1])))
        record = detector._expected[ref][-1]
        record.created_time = expected["created"]
        record.seen_time = expected["seen"]
    position = Point2(*unit["pos"])
    close = [e for e in raw["current_enemies"] if position.distance(Point2(*e["pos"])) <= 12]
    return (
        detector,
        ref,
        unit["orders"],
        position,
        raw["t"],
        frozenset(e["ref"] for e in raw["current_enemies"]),
        tuple(Point2(*e["pos"]) for e in close),
    )


def check(data):
    detector, ref, orders, position, t, hostiles, points = data
    return detector.check_unit(
        ref, orders, t, position=position, auto_attack_targets=hostiles, auto_attack_points=points
    )


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_recorded_fresh_forward_waypoint_does_not_cancel_the_whole_strategy(case):
    data = replay(case)
    point = data[2][0]["target_point"]
    distance = data[3].distance(Point2(point["x"], point["y"]))
    assert 2.5 < distance < 2.51
    assert not check(data)
    assert any(e.seen_time == data[4] for e in data[0]._expected[data[1]])


@pytest.mark.parametrize(
    "variant",
    [
        "stale",
        "never_seen",
        "unregistered",
        "no_hostile",
        "unknown_hostile",
        "backwards",
        "sideways",
        "large_step",
        "other_ref",
        "stop",
        "mixed_queue",
        "registered_move",
    ],
)
def test_the_precision_band_is_not_a_general_permission_for_other_moves(variant):
    data = list(replay(CASES[0]))
    detector, ref, orders, position, t, hostiles, points = data
    if variant in {"stale", "never_seen"}:
        for e in detector._expected[ref]:
            e.seen_time = t - 1.01 if variant == "stale" else None
    elif variant == "unregistered":
        detector.clear()
    elif variant == "no_hostile":
        data[5], data[6] = frozenset(), ()
    elif variant == "unknown_hostile":
        data[5] = frozenset()
    elif variant in {"backwards", "sideways", "large_step"}:
        dx, dy = 33.5 - position.x, 138.5 - position.y
        size = math.hypot(dx, dy)
        dx, dy = dx / size, dy / size
        if variant == "backwards":
            dx, dy = -dx, -dy
        if variant == "sideways":
            dx, dy = -dy, dx
        length = 2.52 if variant == "large_step" else 2.504
        orders[0]["target_point"] = {"x": position.x + dx * length, "y": position.y + dy * length}
    elif variant == "other_ref":
        data[1] = "unregistered-ref"
    elif variant == "stop":
        data[2] = [{"ability": "STOP"}]
    elif variant == "mixed_queue":
        orders.append({"ability": "STOP"})
    elif variant == "registered_move":
        for e in detector._expected[ref]:
            e.ability = "MOVE"
    assert check(data)
