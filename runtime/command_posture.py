"""Short-lived, player-approved modifiers to the adaptive infantry strategy."""

from dataclasses import replace
from typing import Any

from flow.atoms import EvaluationContext, eval_predicate
from runtime.strategy_state import StrategyRuntimeState

KEY = "_command_posture"


def current(state: StrategyRuntimeState, now: float, *, unsafe: bool = False) -> dict[str, Any]:
    order: dict[str, Any] = state.variables.get(KEY, {})
    if order.get("phase") == "retreat" and order["choice"] == "MASS" and state.active_step_id == "regroup":
        order["phase"] = "regroup"
    if order and (
        unsafe
        or state.status != "RUNNING"
        or state.active_step_id != order["phase"]
        or not order["since"] <= now < order["until"]
        or state.ir.source.get("strategy_id") != "sustain_push"
        or not state.ir.params.get("adaptive", True)
    ):
        state.variables.pop(KEY, None)
        return {}
    return order


def note(order: dict[str, Any], now: float, reason: str, before: int, after: int, count: int) -> None:
    """One witnessed divergence from the ordinary rule, not a count per tick."""
    if order and "effect" not in order:
        order["effect"] = dict(at=now, reason=reason, before=before, after=after, count=count)


def rally_required(
    state: StrategyRuntimeState, ctx: EvaluationContext, unsafe: bool, normal: int, size: int, ready: bool
) -> int:
    now = ctx.game_state.game_time
    order = current(state, now, unsafe=unsafe)
    if order.get("choice") != "MASS" or state.active_step_id != "regroup":
        return normal
    target = max(normal, int(order["target"]))
    if ready and normal <= size < target and "effect" not in order:
        # Evaluate the real unmodified Flow guards on this frame, including
        # cancellation, arrival at the ramp and minimum regroup duration.
        original = replace(ctx, params={**ctx.params, "_battle_required": normal, "_battle_ready": ready})
        for step in state.ir.steps:
            if step.step_id != "regroup":
                continue
            for branch in step.branches:
                if branch.when is None or eval_predicate(branch.when, original):
                    if branch.branch_id == "ready":
                        note(order, now, "wait_for_wave", normal, target, size)
                    break
    return target


def support_minimum(order: dict[str, Any], normal: int, safe: bool, age: float, quiet: bool, front: int) -> int:
    if safe and quiet and front >= 10:
        if order.get("choice") == "LINK" and age >= 12:
            return 3
        if normal and order.get("choice") == "COLUMN":
            return max(10, normal)
    return normal
