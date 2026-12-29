"""CommandPolicy tests (M8 / M0.5-2)."""

from __future__ import annotations

from driver import CommandPolicy

SPEC_003_ACTIONS = {
    "move_to",
    "attack_move_to",
    "hold_position",
    "follow",
    "focus_fire",
    "load",
    "unload",
    "use_ability",
    "patrol",
    "stop",
}


def test_policy_covers_spec_003_actions() -> None:
    policy = CommandPolicy.load()
    assert SPEC_003_ACTIONS.issubset(set(policy.actions()))


def test_verified_actions_subset() -> None:
    policy = CommandPolicy.load()
    verified = set(policy.verified_actions())
    assert {"move_to", "attack_move_to", "hold_position", "patrol", "stop", "focus_fire"}.issubset(verified)
    assert "follow" in verified
    assert "use_ability" in verified
    assert "load" in verified
    assert "unload" in verified


def test_micro_actions_are_not_pending() -> None:
    policy = CommandPolicy.load()
    for action in ("load", "unload", "use_ability"):
        entry = policy.get(action)
        assert entry is not None
        assert entry.status != "pending"


def test_follow_and_use_ability_verified() -> None:
    policy = CommandPolicy.load()
    follow = policy.get("follow")
    use_ability = policy.get("use_ability")
    assert follow is not None
    assert follow.status == "verified"
    assert use_ability is not None
    assert use_ability.status == "verified"


def test_cancel_policy_verified() -> None:
    policy = CommandPolicy.load()
    cancel = policy.get("cancel")
    assert cancel is not None
    assert cancel.status == "verified"


def test_load_unload_verified() -> None:
    policy = CommandPolicy.load()
    load = policy.get("load")
    unload = policy.get("unload")
    assert load is not None
    assert load.status == "verified"
    assert unload is not None
    assert unload.status == "verified"
