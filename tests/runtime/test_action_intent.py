"""action_to_intent guard tests (004 remediation, phase 1a).

A Flow action that cannot possibly move a unit must not become an Intent, because the
driver reports every queued Intent as ``ok=True``: such an Intent is a silent no-op
that looks like success.  The guard is per-kind, since hold_position / stop / unload /
use_ability are legitimately target-less.
"""

from __future__ import annotations

from game import Point2
from runtime.action_intent import action_to_intent


def _action(action: str, params: dict | None = None) -> dict:
    return {
        "type": "group_action",
        "slot": "main",
        "type_ref": "terran/marine",
        "action": action,
        "params": {} if params is None else params,
    }


def test_target_requiring_action_without_target_is_dropped() -> None:
    for action in ("move_to", "attack_move_to", "patrol", "focus_fire", "follow", "load"):
        assert action_to_intent(_action(action), ["u1"]) is None, action
        assert action_to_intent(_action(action, {"target": None}), ["u1"]) is None, action


def test_target_requiring_action_with_target_becomes_intent() -> None:
    intent = action_to_intent(_action("attack_move_to", {"target": Point2(101.0, 100.0)}), ["u1", "u2"])
    assert intent is not None
    assert intent.kind == "attack"
    assert intent.target == Point2(101.0, 100.0)
    assert intent.unit_refs == ("u1", "u2")


def test_target_less_actions_are_still_emitted() -> None:
    for action, kind in (
        ("hold_position", "hold_position"),
        ("stop", "stop"),
        ("unload", "unload"),
        ("use_ability", "use_ability"),
    ):
        intent = action_to_intent(_action(action), ["u1"])
        assert intent is not None, action
        assert intent.kind == kind
        assert intent.target is None


def test_action_without_units_is_dropped() -> None:
    assert action_to_intent(_action("move_to", {"target": Point2(1.0, 2.0)}), []) is None
    assert action_to_intent(_action("hold_position"), []) is None


def test_non_group_and_unknown_actions_are_dropped() -> None:
    assert action_to_intent({"type": "exit_step", "kind": "done"}, ["u1"]) is None
    assert action_to_intent(_action("teleport_to_moon", {"target": Point2(1.0, 1.0)}), ["u1"]) is None
