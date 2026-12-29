"""User takeover detection (ADR-0006 §7).

The V1 fingerprint was "every ability this unit ever received from flow": once flow sent a
MOVE, a player MOVE could never be told apart again.  It also ignored the target entirely,
so re-issuing the same ability to a different point was invisible.

This detector compares ``(ability, target)`` signatures instead:

- every submitted intent records the ability and a target signature (point/tag/text);
- a matching order is ours; while it persists it keeps refreshing its own expectation, so a
  long MOVE does not turn into a false takeover on the next frame;
- an order with the same ability but a different target, or an ability we never issued, is
  takeover.  Target-less orders (HOLD/STOP) match on ability only, which is the honest limit
  of this heuristic;
- expectations that were never observed expire after ``ttl_seconds`` so a failed intent
  cannot mask a later player command.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from game import Point2

from .native_order_context import native_order_anchor, stationary_reserve_order

AUTO_ORDER_WHITELIST = {
    "HARVEST_GATHER",
    "HARVEST_RETURN",
    "HARVEST_MOVE",
}

EXPECTATION_TTL_SECONDS = 10.0
# Orders snap to the SC2 grid/target point; 2.5 world units is inside the same order's
# tolerance (the e2e semantics checks use a similar snap for ATTACK).
POINT_TOLERANCE = 2.5

TargetKey = tuple[str, Any]


@dataclass(slots=True)
class _Expectation:
    ability: str
    target: TargetKey | None
    created_time: float | None = None
    seen_time: float | None = None
    is_build: bool = False
    placement_bound: float = 0.0


def _order_ability(order: Any) -> str:
    if isinstance(order, str):
        return order
    if isinstance(order, dict):
        return str(order.get("ability", ""))
    return ""


def _order_target(order: Any) -> TargetKey | None:
    if not isinstance(order, dict):
        return None
    point = order.get("target_point")
    if isinstance(point, dict) and "x" in point and "y" in point:
        return ("point", (float(point["x"]), float(point["y"])))
    tag = order.get("target_tag")
    if tag is not None:
        return ("tag", str(tag))
    target = order.get("target")
    if target:
        return ("text", str(target))
    return None


def _intent_target(intent: Any) -> TargetKey | None:
    target = getattr(intent, "target", None)
    if target is None:
        return None
    x = getattr(target, "x", None)
    y = getattr(target, "y", None)
    if x is not None and y is not None:
        return ("point", (float(x), float(y)))
    if getattr(intent, "kind", None) == "focus_fire" and str(target).isdecimal():
        # The native attack echo carries a numeric target_tag, including for structures.
        return ("tag", str(target))
    return ("text", str(target))


def _targets_match(expected: TargetKey, actual: TargetKey, *, is_build: bool = False, bound: float = 0.0) -> bool:
    # Build and direct-fire echoes can carry the same numeric tag as text.
    if (is_build or expected[0] == "tag") and {expected[0], actual[0]} <= {"text", "tag"}:
        return str(expected[1]) == str(actual[1])
    if is_build:
        if expected[0] != "point" or actual[0] != "point":
            return False
        ex, ey = expected[1]
        ax, ay = actual[1]
        return bool(max(abs(ex - ax), abs(ey - ay)) <= bound)
    if expected[0] != actual[0]:
        return False
    if expected[0] == "point":
        ex, ey = expected[1]
        ax, ay = actual[1]
        return math.dist((ex, ey), (ax, ay)) <= max(POINT_TOLERANCE, bound)
    return str(expected[1]) == str(actual[1])


def _matches(expectation: _Expectation, ability: str, target: TargetKey | None) -> bool:
    if expectation.ability != ability:
        return False
    if expectation.is_build:
        assert expectation.target is not None
        return target is not None and _targets_match(
            expectation.target, target, is_build=True, bound=expectation.placement_bound
        )
    if expectation.target is None or target is None:
        return True
    return _targets_match(expectation.target, target, bound=expectation.placement_bound)


def _attack_anchor(
    expectation: _Expectation, order: Any, position: Point2 | None, *, combat_resume: bool = False
) -> bool:
    if expectation.ability != "ATTACK" or expectation.target is None or expectation.target[0] != "point":
        return False
    ability, target = _order_ability(order), _order_target(order)
    if target is None or target[0] != "point":
        return False
    # Pursuit distance is not return-target identity: a native chase may leave the
    # original destination far behind. The combat prefix and exact old destination
    # explain its queued return; arbitrary MOVE destinations still do not match.
    if ability == "MOVE" and combat_resume and _targets_match(expectation.target, target):
        return True
    if (
        ability == "MOVE"
        and combat_resume
        and position is not None
        and math.hypot(target[1][0] - position.x, target[1][1] - position.y) <= POINT_TOLERANCE
    ):
        return True
    if ability != "ATTACK" and (
        ability != "MOVE"
        or position is None
        or math.hypot(target[1][0] - position.x, target[1][1] - position.y) > POINT_TOLERANCE
    ):
        return False
    return _matches(expectation, "ATTACK", target)


def _combat_prefix(order: Any, position: Point2 | None, targets: frozenset[str], points: tuple[Point2, ...]) -> bool:
    target = _order_target(order)
    if _order_ability(order) != "ATTACK" or target is None:
        return False
    if target[0] == "tag":
        return str(target[1]) in targets
    return bool(
        target[0] == "point"
        and (
            (position is not None and math.hypot(target[1][0] - position.x, target[1][1] - position.y) <= 12)
            or any(math.hypot(target[1][0] - p.x, target[1][1] - p.y) <= 3 for p in points)
        )
    )


@dataclass(slots=True)
class UserTakeoverDetector:
    """Order-fingerprint detector with target matching and expectation TTL."""

    auto_order_whitelist: set[str] = field(default_factory=lambda: set(AUTO_ORDER_WHITELIST))
    ttl_seconds: float = EXPECTATION_TTL_SECONDS
    _expected: dict[str, list[_Expectation]] = field(default_factory=dict)
    _hostile_positions: dict[str, tuple[Point2, float]] = field(default_factory=dict)
    _known_hostiles: dict[str, None] = field(default_factory=dict)

    def observe_hostiles(
        self, points: Iterable[tuple[str, Point2]], now: float, *, non_hostile_refs: Iterable[str] = ()
    ) -> list[tuple[str, Point2]]:
        # Identity is not a current-position estimate. Keep bounded per-game ownership
        # history for native pursuit orders, while positions expire after one second.
        self._hostile_positions = {
            ref: item for ref, item in self._hostile_positions.items() if 0 <= now - item[1] <= 1
        }
        for ref, pos in points:
            self._hostile_positions[ref] = (pos, now)
            self._known_hostiles.pop(ref, None)
            self._known_hostiles[ref] = None
        for ref in non_hostile_refs:
            self._known_hostiles.pop(ref, None)
            self._hostile_positions.pop(ref, None)
        while len(self._known_hostiles) > 2048:
            self._known_hostiles.pop(next(iter(self._known_hostiles)))
        return [(ref, item[0]) for ref, item in self._hostile_positions.items()]

    def known_hostile_refs(self) -> frozenset[str]:
        return frozenset(self._known_hostiles)

    def recent_hostile_refs(self, now: float) -> frozenset[str]:
        return frozenset(ref for ref, item in self._hostile_positions.items() if 0 <= now - item[1] <= 1)

    def register_intent(self, intent: Any, *, catalog: Any = None) -> None:
        """Record what we expect this unit to do; builds need a catalog fingerprint."""
        fingerprint = _fingerprint(intent, catalog)
        if fingerprint is None:
            return
        ability, target, is_build, bound = fingerprint
        for ref in intent.unit_refs:
            bucket = self._expected.setdefault(ref, [])
            bucket.append(_Expectation(ability, target, is_build=is_build, placement_bound=bound))
            del bucket[:-8]  # bounded history per unit

    def check_unit(
        self,
        unit_ref: str,
        orders: Any,
        game_time: float | None = None,
        *,
        position: Point2 | None = None,
        auto_attack_targets: frozenset[str] = frozenset(),
        auto_attack_points: tuple[Point2, ...] = (),
        available_reserve: bool = False,
    ) -> bool:
        """True when a current order cannot be explained by one of our submitted intents."""
        expectations = self._expected.get(unit_ref)
        if not expectations:
            if available_reserve and stationary_reserve_order(orders, position):
                return False
            return any(
                _order_ability(order) and _order_ability(order) not in self.auto_order_whitelist for order in orders
            )
        cutoff = None if game_time is None else game_time - self.ttl_seconds
        if cutoff is not None:
            expectations[:] = [
                expectation
                for expectation in expectations
                if expectation.seen_time is not None
                or expectation.created_time is None
                or expectation.created_time >= cutoff
            ]
            for expectation in expectations:
                if expectation.created_time is None:
                    expectation.created_time = game_time
        orders = list(orders)
        # SC2 can temporarily prepend an enemy ATTACK while retaining the destination
        # of our attack-move. Neither an unrelated order nor a bare target-tag suffices.
        attack_move_anchor, anchor_expectation = next(
            (
                (index, e)
                for index, order in enumerate(orders)
                for e in expectations
                if _attack_anchor(
                    e,
                    order,
                    position,
                    combat_resume=index > 0
                    and _combat_prefix(orders[index - 1], position, auto_attack_targets, auto_attack_points),
                )
                or native_order_anchor(
                    e.ability,
                    e.target,
                    _order_ability(order),
                    _order_target(order),
                    position,
                    e.seen_time,
                    game_time,
                    len(orders),
                    index > 0 and _combat_prefix(orders[index - 1], position, auto_attack_targets, auto_attack_points),
                    nearby_hostile=bool(auto_attack_targets and auto_attack_points),
                )
            ),
            (-1, None),
        )
        matched_any: set[int] = set()
        for order_index, order in enumerate(orders):
            ability = _order_ability(order)
            if not ability or ability in self.auto_order_whitelist:
                continue
            target = _order_target(order)
            if order_index == attack_move_anchor and ability == "MOVE":
                assert anchor_expectation is not None
                if game_time is not None:
                    anchor_expectation.seen_time = game_time
                continue
            if (
                ability in {"ATTACK", "MOVE"}
                and order_index < attack_move_anchor
                and target is not None
                and (
                    (ability == "ATTACK" and target[0] == "tag" and str(target[1]) in auto_attack_targets)
                    or (
                        target[0] == "point"
                        and (
                            (
                                position is not None
                                and math.hypot(target[1][0] - position.x, target[1][1] - position.y) <= 12
                            )
                            or any(
                                math.hypot(target[1][0] - p.x, target[1][1] - p.y) <= 3.0 for p in auto_attack_points
                            )
                        )
                    )
                )
            ):
                continue
            # Observed native collision avoidance can briefly MOVE a combat unit back
            # within snap precision. This deliberately does not explain a distant MOVE.
            if (
                ability == "MOVE"
                and position is not None
                and target is not None
                and target[0] == "point"
                and math.hypot(target[1][0] - position.x, target[1][1] - position.y) <= POINT_TOLERANCE
                and any(e.ability in {"ATTACK", "HOLDPOSITION"} for e in expectations)
            ):
                continue
            matched = next(
                (expectation for expectation in expectations if _matches(expectation, ability, target)),
                None,
            )
            if matched is None:
                return True
            matched_any.add(id(matched))
            if game_time is not None:
                matched.seen_time = game_time
        if cutoff is not None:
            # An observed order keeps refreshing itself while it persists; after it stops,
            # the existing TTL applies so a late player BUILD is not masked forever.
            expectations[:] = [
                expectation
                for expectation in expectations
                if expectation.seen_time is None or expectation.seen_time >= cutoff
            ]
        return False

    def retain(self, unit_refs: Any) -> None:
        """Drop expectations for units no longer controlled by flow."""
        active = set(unit_refs)
        for ref in list(self._expected):
            if ref not in active:
                del self._expected[ref]

    def clear(self) -> None:
        self._expected.clear()
        self._hostile_positions.clear()
        self._known_hostiles.clear()


def _fingerprint(intent: Any, catalog: Any) -> tuple[str, TargetKey | None, bool, float] | None:
    """(ability, target, is_build, placement_bound) from the real catalog; never guessed."""
    kind = getattr(intent, "kind", "")
    target = _intent_target(intent)
    if kind in {"build", "morph"}:
        type_ref = getattr(intent, "type_ref", None)
        if catalog is None or not type_ref or target is None:
            return None
        try:
            entry = catalog.resolve(type_ref)
        except KeyError:
            return None
        if (
            getattr(entry, "kind", None) != "structure"
            or getattr(entry, "is_addon", False)
            or not getattr(entry, "production_ability", None)
        ):
            return None
        if kind == "morph" and not getattr(entry, "place_on_geyser", False):
            return None
        if not getattr(entry, "place_on_geyser", False) and target[0] != "point":
            return None
        bound = 12.0 if str(type_ref).startswith("zerg/") else 10.0
        return str(entry.production_ability), target, True, bound
    ability = _intent_ability(intent)
    if ability is None:
        return None
    # Attack destinations can snap around an occupied town hall footprint. MOVE
    # keeps its original 2.5 tolerance; only point ATTACK gets this bounded allowance.
    bound = 5.0 if ability == "ATTACK" and target is not None and target[0] == "point" else 0.0
    return ability, target, False, bound


def _intent_ability(intent: Any) -> str | None:
    mapping = {
        "move": "MOVE",
        "attack": "ATTACK",
        "focus_fire": "ATTACK",
        "hold_position": "HOLDPOSITION",
        "patrol": "PATROL",
        "stop": "STOP",
        "follow": "MOVE",
        "gather": "HARVEST_GATHER",
        "load": "LOAD_MEDIVAC",
        "unload": "UNLOADALLAT",
    }
    if intent.kind == "use_ability":
        params = getattr(intent, "params", None) or {}
        ability = params.get("ability") if hasattr(params, "get") else None
        return str(ability).upper() if ability else None
    return mapping.get(intent.kind)
