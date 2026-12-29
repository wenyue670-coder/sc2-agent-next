"""Native two-order diagonal avoidance, never a general MOVE allowance."""

import json
from pathlib import Path

import pytest

from game import Point2
from runtime.user_takeover import UserTakeoverDetector, _Expectation

CASE = json.loads((Path(__file__).parents[1] / "fixtures/native_diagonal_resume.json").read_text("utf-8"))


def detector():
    result = UserTakeoverDetector()
    ref = CASE["unit"]["ref"]
    result._expected[ref] = [
        _Expectation(
            e["ability"], (e["target"][0], tuple(e["target"][1])), created_time=e["created"], seen_time=e["seen"]
        )
        for e in CASE["expectations"]
    ]
    return result


def test_recorded_recent_diagonal_combat_resume_is_not_player_cancel():
    unit = CASE["unit"]
    assert CASE["native_target"]["native_type"] == "HATCHERY" and CASE["native_target"]["is_enemy"]
    assert not detector().check_unit(
        unit["ref"],
        unit["orders"],
        CASE["t"],
        position=Point2(*unit["pos"]),
        auto_attack_targets=frozenset(CASE["hostile_refs"]),
    )


@pytest.mark.parametrize(
    "change",
    [
        "unregistered",
        "unseen",
        "stale",
        "unknown_enemy",
        "wrong_ref",
        "outside_axis",
        "extra_stop",
        "extra_move",
        "move_alone",
        "non_attack_expectation",
    ],
)
def test_diagonal_context_preserves_unexplained_orders(change):
    unit = CASE["unit"]
    ref = unit["ref"]
    d = detector()
    orders = json.loads(json.dumps(unit["orders"]))
    if change == "unregistered":
        d.clear()
    if change == "unseen":
        for e in d._expected[ref]:
            e.seen_time = None
    if change == "non_attack_expectation":
        for e in d._expected[ref]:
            e.ability = "MOVE"
    if change == "outside_axis":
        orders[1]["target_point"] = {"x": unit["pos"][0] + 2.6, "y": unit["pos"][1] + 1}
    if change == "extra_stop":
        orders.append({"ability": "STOP"})
    if change == "extra_move":
        orders.append({"ability": "MOVE", "target_point": {"x": 70, "y": 70}})
    if change == "move_alone":
        orders = orders[1:]
    assert d.check_unit(
        "another" if change == "wrong_ref" else ref,
        orders,
        CASE["t"] + (2 if change == "stale" else 0),
        position=Point2(*unit["pos"]),
        auto_attack_targets=frozenset() if change == "unknown_enemy" else frozenset(CASE["hostile_refs"]),
    )


def test_diagonal_native_context_refreshes_only_while_it_is_observed():
    unit = CASE["unit"]
    d = detector()
    for delta in (0, 0.2, 0.4, 0.8, 1.2):
        assert not d.check_unit(
            unit["ref"],
            unit["orders"],
            CASE["t"] + delta,
            position=Point2(*unit["pos"]),
            auto_attack_targets=frozenset(CASE["hostile_refs"]),
        )
    assert not d.check_unit(unit["ref"], [], CASE["t"] + 1.5)
    assert d.check_unit(
        unit["ref"],
        unit["orders"],
        CASE["t"] + 3,
        position=Point2(*unit["pos"]),
        auto_attack_targets=frozenset(CASE["hostile_refs"]),
    )
