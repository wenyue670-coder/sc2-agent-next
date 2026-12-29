"""Exact stopped-frame witnesses; an unidentified target is deliberately not waived."""

import json
from pathlib import Path

import pytest

from game import Point2
from game.events import Intent
from runtime.user_takeover import UserTakeoverDetector, _Expectation

CASES = json.loads((Path(__file__).parents[1] / "fixtures/native_takeover_repeat.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["case"] + "-" + c["unit"]["ref"])
def test_real_stopped_frame_reliability(case):
    detector = UserTakeoverDetector()
    unit = case["unit"]
    detector._expected[unit["ref"]] = [
        _Expectation(
            e["ability"],
            None
            if e["target"] is None
            else (e["target"][0], tuple(e["target"][1]) if e["target"][0] == "point" else e["target"][1]),
            created_time=e["created"],
            seen_time=e["seen"],
        )
        for e in case["expectations"]
    ]
    taken = detector.check_unit(
        unit["ref"],
        unit["orders"],
        case["t"],
        position=Point2(*unit["pos"]),
        auto_attack_targets=frozenset(case["hostile_refs"]),
    )
    assert taken is case["unexplained_target_identity"]


@pytest.mark.parametrize("change", ["unregistered", "unknown_enemy", "different_ref", "trailing_stop", "trailing_move"])
def test_hold_attack_context_keeps_player_overrides(change):
    detector = UserTakeoverDetector()
    if change != "unregistered":
        detector.register_intent(Intent(kind="hold_position", unit_refs=("m",)))
    orders = [{"ability": "ATTACK", "target_tag": 99}, {"ability": "HOLDPOSITION", "target_tag": 0}]
    if change == "trailing_stop":
        orders.append({"ability": "STOP"})
    if change == "trailing_move":
        orders.append({"ability": "MOVE", "target_point": {"x": 30, "y": 30}})
    assert detector.check_unit(
        "other" if change == "different_ref" else "m",
        orders,
        1,
        position=Point2(10, 10),
        auto_attack_targets=frozenset() if change == "unknown_enemy" else frozenset({"99"}),
    )


@pytest.mark.parametrize("change", ["unseen_expectation", "stale", "wrong_goal", "far_body", "extra_stop", "wrong_ref"])
def test_recent_return_does_not_explain_unrelated_move(change):
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    if change != "unseen_expectation":
        assert not detector.check_unit("m", [{"ability": "ATTACK", "target_point": {"x": 142.5, "y": 33.5}}], 1)
    orders = [{"ability": "MOVE", "target_point": {"x": 143, "y": 33.5}}]
    if change == "wrong_goal":
        orders[0]["target_point"] = {"x": 146, "y": 33.5}
    if change == "extra_stop":
        orders.append({"ability": "STOP"})
    assert detector.check_unit(
        "other" if change == "wrong_ref" else "m",
        orders,
        3 if change == "stale" else 1.2,
        position=Point2(100, 100) if change == "far_body" else Point2(139, 34),
    )


def test_native_return_persists_but_stops_masking_after_it_disappears():
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="attack", unit_refs=("m",), target=Point2(142.5, 33.5)))
    attack = {"ability": "ATTACK", "target_point": {"x": 142.5, "y": 33.5}}
    move = {"ability": "MOVE", "target_point": {"x": 143, "y": 33.5}}
    assert not detector.check_unit("m", [attack], 1)
    for t in (1.2, 1.4, 2, 2.5, 3):
        assert not detector.check_unit("m", [move], t, position=Point2(139, 34))
    assert not detector.check_unit("m", [], 3.5)
    assert detector.check_unit("m", [move], 5, position=Point2(139, 34))
