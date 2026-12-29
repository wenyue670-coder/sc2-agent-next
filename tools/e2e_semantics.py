"""Pure Intent/order semantic checks shared by the real-machine E2E scripts.

004 remediation, phase 2.  The old smoke test only asked "did ANY unit end up with ANY
of the expected abilities", which stays green when the target is a fabricated (0, 0) and
even when the ability came from an enemy unit.  The checks here answer the real question:

1. did the Intent carry a usable target (present, not the map origin, inside the
   playable area);
2. did the units the Intent named actually receive a matching order, with an order
   target close to what we asked for.

This module deliberately imports nothing from ``driver``/``sc2``, so it is unit-testable
without StarCraft II - which is how the negative validation ("an (0,0) target must fail")
became a permanent test instead of a one-off manual experiment.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "DEFAULT_TOLERANCE",
    "DEFAULT_WINDOW_FRAMES",
    "INTENT_ABILITY",
    "IntentVerifier",
    "PlayableArea",
    "playable_area_from_geometry",
]

# burnysc2 reports order abilities through AbilityData.id, i.e. the generic remap:
# MOVE_MOVE -> MOVE, ATTACK_ATTACK -> ATTACK, PATROL_PATROL -> PATROL,
# HOLDPOSITION_HOLD -> HOLDPOSITION.  These are the names that come back in orders.
INTENT_ABILITY: dict[str, str] = {
    "move": "MOVE",
    "attack": "ATTACK",
    "hold_position": "HOLDPOSITION",
    "patrol": "PATROL",
    "stop": "STOP",
    "focus_fire": "ATTACK",
    "follow": "MOVE",
}

# Kinds whose whole purpose is a map target: these must never be submitted target-less.
TARGETED_KINDS = frozenset({"move", "attack", "patrol"})

# SC2 snaps move/attack targets to pathable ground, so an exact match is not expected.
DEFAULT_TOLERANCE = 2.0
DEFAULT_WINDOW_FRAMES = 10


@dataclass(frozen=True, slots=True)
class PlayableArea:
    tl_x: float
    tl_y: float
    br_x: float
    br_y: float

    def contains(self, x: float, y: float) -> bool:
        return self.tl_x <= x <= self.br_x and self.tl_y <= y <= self.br_y


def playable_area_from_geometry(geometry: dict[str, Any] | None) -> PlayableArea | None:
    """Playable rectangle from captured map geometry, or None when not captured."""
    if not geometry:
        return None
    area = geometry.get("playable_area") or {}
    tl = area.get("tl") or {}
    br = area.get("br") or {}
    if "x" not in tl or "y" not in tl or "x" not in br or "y" not in br:
        return None
    return PlayableArea(float(tl["x"]), float(tl["y"]), float(br["x"]), float(br["y"]))


def _point_of(value: Any) -> tuple[float, float] | None:
    """Accept Point2, (x, y) or {"x":, "y":} - E2E data crosses several shapes."""
    if value is None:
        return None
    x = getattr(value, "x", None)
    y = getattr(value, "y", None)
    if x is not None and y is not None:
        return float(x), float(y)
    if isinstance(value, dict) and "x" in value and "y" in value:
        return float(value["x"]), float(value["y"])
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        try:
            return float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None
    return None


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


@dataclass(slots=True)
class _Pending:
    kind: str
    ability: str
    unit_refs: tuple[str, ...]
    target: tuple[float, float] | None
    submitted_frame: int
    game_time: float


@dataclass(slots=True)
class IntentVerifier:
    """Records submitted Intents and verifies the orders they produced.

    ``record`` validates target semantics immediately; ``observe`` is fed every frame and
    matches pending Intents against the orders of the units they named.
    """

    area: PlayableArea | None = None
    tolerance: float = DEFAULT_TOLERANCE
    window_frames: int = DEFAULT_WINDOW_FRAMES
    violations: list[str] = field(default_factory=list)
    recorded: int = 0
    matched: int = 0
    unmatched: list[str] = field(default_factory=list)
    _pending: list[_Pending] = field(default_factory=list)

    def record(self, intents: Any, frame: int, game_time: float = 0.0) -> None:
        for intent in intents:
            kind = getattr(intent, "kind", "")
            target = _point_of(getattr(intent, "target", None))
            self.recorded += 1
            self.violations.extend(self._target_violations(kind, target))
            ability = INTENT_ABILITY.get(kind)
            unit_refs = tuple(str(r) for r in getattr(intent, "unit_refs", ()) or ())
            if not unit_refs:
                self.violations.append(f"{kind}: Intent has no unit_refs, nothing can execute it")
                continue
            if ability is None:
                continue
            self._pending.append(
                _Pending(
                    kind=kind,
                    ability=ability,
                    unit_refs=unit_refs,
                    target=target,
                    submitted_frame=frame,
                    game_time=game_time,
                )
            )

    def _target_violations(self, kind: str, target: tuple[float, float] | None) -> list[str]:
        if kind not in TARGETED_KINDS:
            return []
        if target is None:
            return [f"{kind}: target is missing"]
        if target == (0.0, 0.0):
            return [f"{kind}: target is the fabricated map origin (0, 0)"]
        if self.area is not None and not self.area.contains(*target):
            return [f"{kind}: target {target} is outside the playable area"]
        return []

    def observe(self, units: Any, frame: int) -> None:
        """Match pending Intents against this frame's own-unit orders."""
        by_ref = {
            str(getattr(u, "unit_ref", "")): u
            for u in units
            if getattr(u, "owner", None) == 0  # only our units may satisfy our Intents
        }
        still_pending: list[_Pending] = []
        for pending in self._pending:
            if self._is_satisfied(pending, by_ref):
                self.matched += 1
                continue
            if frame - pending.submitted_frame >= self.window_frames:
                self.unmatched.append(
                    f"{pending.kind} at t={pending.game_time:.1f}s: no matching {pending.ability} order "
                    f"on units {pending.unit_refs} within {self.window_frames} frames"
                )
                continue
            still_pending.append(pending)
        self._pending = still_pending

    def _is_satisfied(self, pending: _Pending, by_ref: dict[str, Any]) -> bool:
        for ref in pending.unit_refs:
            unit = by_ref.get(ref)
            if unit is None:
                continue
            for order in getattr(unit, "orders", ()) or ():
                if order.get("ability") != pending.ability:
                    continue
                if pending.target is None:
                    return True
                order_point = _point_of(order.get("target_point"))
                if order_point is None:
                    # A unit-targeted order (attack a unit) satisfies an attack Intent.
                    if order.get("target_tag") is not None:
                        return True
                    continue
                if _distance(order_point, pending.target) <= self.tolerance:
                    return True
        return False

    def finish(self) -> None:
        """Close the window: anything still pending never produced an order."""
        for pending in self._pending:
            self.unmatched.append(
                f"{pending.kind} at t={pending.game_time:.1f}s: no matching {pending.ability} order "
                f"on units {pending.unit_refs} before the game ended"
            )
        self._pending = []

    @property
    def ok(self) -> bool:
        return not self.violations and not self.unmatched

    def summary(self) -> str:
        return (
            f"intents_recorded={self.recorded} orders_matched={self.matched} "
            f"target_violations={len(self.violations)} unmatched={len(self.unmatched)}"
        )

    def failure_report(self) -> str:
        lines = [*self.violations, *self.unmatched]
        return "\n".join(f"  - {line}" for line in lines)
