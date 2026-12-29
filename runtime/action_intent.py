"""Convert Flow action dicts to game Intents (M8 command path)."""

from __future__ import annotations

from typing import Any

from game.events import Intent

_ACTION_TO_KIND = {
    "move_to": "move",
    "attack_move_to": "attack",
    "hold_position": "hold_position",
    "patrol": "patrol",
    "focus_fire": "focus_fire",
    "follow": "follow",
    "stop": "stop",
    "load": "load",
    "unload": "unload",
    "use_ability": "use_ability",
}

# Kinds the driver can only execute with a target (driver/real_game_port.py::_apply_intent
# ignores them otherwise).  hold_position / stop / unload / use_ability are legitimately
# target-less, so they must NOT be filtered by the target guard.
_TARGET_REQUIRED_KINDS = frozenset({"move", "attack", "patrol", "focus_fire", "follow", "load"})


def action_to_intent(
    action: dict[str, Any],
    unit_refs: list[str],
    seq: int = 0,
    game_time: float = 0.0,
) -> Intent | None:
    """Convert one Flow group_action into an Intent.

    Returns None for non-group actions, unknown actions, and for actions that cannot
    possibly do anything in the game:

    - a target-requiring kind whose target is missing (a predicate returned None
      because its data was not available) — emitting it would previously produce a
      command aimed at a fabricated (0, 0);
    - an empty ``unit_refs`` — no unit would ever match it in the driver.

    Both cases are silent no-ops in SC2, so they are dropped here instead of being
    reported as successfully applied commands.
    """
    if action.get("type") != "group_action":
        return None
    kind = _ACTION_TO_KIND.get(action.get("action", ""))
    if kind is None:
        return None
    if not unit_refs:
        return None
    params = action.get("params", {})
    target = params.get("target")
    if target is None and kind in _TARGET_REQUIRED_KINDS:
        return None
    return Intent(
        kind=kind,
        type_ref=action.get("type_ref"),
        target=target,
        unit_refs=tuple(unit_refs),
        params=params,
        reason="flow",
    )
