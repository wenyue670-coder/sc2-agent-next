"""Predicate argument shape signatures (T12).

Pure data + a tiny checker.  The compiler uses this to reject malformed predicate
``args`` containers and arities before anything indexes into them: an IndexError inside
``eval_predicate`` must never be how an author mistake is hidden.

Only container/arity are checked here; a full static type system for dynamic expressions
is a separate, later concern.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# op -> (min_args, max_args); ``None`` max means unbounded.
FIXED_SIGNATURES: dict[str, tuple[int, int | None]] = {
    "not": (1, 1),
    "==": (2, 2),
    "!=": (2, 2),
    "<": (2, 2),
    "<=": (2, 2),
    ">": (2, 2),
    ">=": (2, 2),
    "param": (1, 1),
    "distance": (2, 2),
    "arrived": (3, 3),
    "distance_between": (2, 2),
    "group_center_in_region": (2, 2),
    "group_hp_ratio": (1, 1),
    "unit_count": (1, 1),
    "timer_elapsed": (1, 1),
    "event_occurred": (1, 1),
    "group_center": (1, 1),
}

# Ops whose optional arguments are part of the current runtime-compatible surface.
COMPAT_SIGNATURES: dict[str, tuple[int, int | None]] = {
    "const": (0, 1),
    "and": (0, None),
    "or": (0, None),
    "coalesce": (0, None),
    "group_count": (1, 2),
    "has_building": (1, 3),
    "engaged": (0, 1),
    "under_attack": (0, 1),
    "enemy_visible_in": (0, 1),
    "region_center": (0, 1),
    "damaged_by": (0, 2),
    "enemy_count_near": (2, 2),
    "game_time": (0, 0),
    "strategy_elapsed": (0, 0),
    "step_elapsed": (0, 0),
    "has_ready_base": (0, 0),
    "user_cancel": (0, 0),
    "enemy_center": (0, 0),
}

# Every predicate op the DSL understands must have exactly one signature entry (locked by
# a test against flow.atoms.PREDICATE_OPS so a new atom cannot silently skip validation).
ARGUMENT_SPANS: dict[str, tuple[int, int | None]] = {**FIXED_SIGNATURES, **COMPAT_SIGNATURES}


def _describe(expected: tuple[int, int | None]) -> str:
    low, high = expected
    if high is None:
        return f">={low}"
    if low == high:
        return str(low)
    return f"{low}..{high}"


def check_node(node: Any) -> list[str]:
    """Return shape errors for one AST node; non-predicate data dicts yield nothing."""
    if not isinstance(node, dict):
        return []
    op = node.get("op")
    if op is None or not isinstance(op, str):
        return []  # constant/data dict, or an op the compiler's own op check reports
    args = node.get("args", [])
    if not isinstance(args, list):
        return [f"predicate {op!r}: args must be a list, got {type(args).__name__}"]
    expected = ARGUMENT_SPANS.get(op)
    if expected is None:
        return []
    low, high = expected
    if len(args) < low or (high is not None and len(args) > high):
        return [f"predicate {op!r}: expected {_describe(expected)} args, got {len(args)}"]
    return []


def check_predicates(nodes: Iterable[Any]) -> list[str]:
    """Shape errors for an iterable of predicate nodes (e.g. ``iter_predicate_nodes``)."""
    errors: list[str] = []
    for node in nodes:
        errors.extend(check_node(node))
    return errors
