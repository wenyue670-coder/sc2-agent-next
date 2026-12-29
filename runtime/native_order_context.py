"""Additional native combat anchors with strict target and recent-observation bounds."""

import math
from typing import Any

from game import Point2


def native_order_anchor(
    expected_ability: str,
    expected_target: tuple[str, Any] | None,
    ability: str,
    target: tuple[str, Any] | None,
    position: Point2 | None,
    seen_time: float | None,
    now: float | None,
    queue_size: int,
    combat_prefix: bool,
    nearby_hostile: bool = False,
) -> bool:
    # The paired native trace showed a 2.504-unit forward waypoint during a
    # just-observed attack beside known enemies. The extra0.01 is contextual,
    # not a general increase of the player-MOVE tolerance.
    if (
        expected_ability == "ATTACK"
        and expected_target is not None
        and expected_target[0] == "point"
        and ability == "MOVE"
        and target is not None
        and target[0] == "point"
        and queue_size == 1
        and nearby_hostile
        and position is not None
        and seen_time is not None
        and now is not None
        and 0 <= now - seen_time <= 1
    ):
        step = math.hypot(target[1][0] - position.x, target[1][1] - position.y)
        distance = math.hypot(expected_target[1][0] - position.x, expected_target[1][1] - position.y)
        if 0 < step <= 2.51 and math.dist(expected_target[1], target[1]) <= distance - 0.95 * step:
            return True
    # Native hold-position may shoot a known hostile and retain its targetless HOLD.
    # An unknown attack target, a lone ATTACK or an unregistered HOLD is not covered.
    if expected_ability == "HOLDPOSITION" and expected_target is None:
        return bool(ability == "HOLDPOSITION" and target in (None, ("tag", "0")) and combat_prefix)
    # A recorded native chase used a diagonal local waypoint: each axis was
    # within the existing 2.5 allowance, though Euclidean distance was 2.711.
    # Only a two-order combat queue and a just-observed registered attack get
    # this box-shaped local allowance; ordinary/player MOVE is unchanged.
    if (
        expected_ability == "ATTACK"
        and expected_target is not None
        and expected_target[0] == "point"
        and ability == "MOVE"
        and target is not None
        and target[0] == "point"
        and queue_size == 2
        and combat_prefix
        and position is not None
        and seen_time is not None
        and now is not None
        and 0 <= now - seen_time <= 1
    ):
        return bool(max(abs(target[1][0] - position.x), abs(target[1][1] - position.y)) <= 2.5)
    # A freshly observed attack-move can finish its native chase with just a MOVE
    # to the old destination. Do not grant this to never-seen/stale expectations,
    # distant positions, other destinations, or mixed queues with player overrides.
    return bool(
        expected_ability == "ATTACK"
        and expected_target is not None
        and expected_target[0] == "point"
        and ability == "MOVE"
        and target is not None
        and target[0] == "point"
        and queue_size == 1
        and position is not None
        and seen_time is not None
        and now is not None
        and 0 <= now - seen_time <= 1
        and math.hypot(position.x - expected_target[1][0], position.y - expected_target[1][1]) <= 12
        and math.dist(expected_target[1], target[1]) <= 2.5
    )


def stationary_reserve_order(orders: Any, position: Point2 | None) -> bool:
    """A single structured MOVE to this exact point has no displacement.

    The caller must establish free infantry ownership and no registered expectation.
    This is not a global MOVE whitelist or a claim about the input's author.
    """
    if position is None or not isinstance(orders, (list, tuple)) or len(orders) != 1:
        return False
    order = orders[0]
    if not isinstance(order, dict) or order.get("ability") != "MOVE" or order.get("target_tag") is not None:
        return False
    point = order.get("target_point")
    if not isinstance(point, dict):
        return False
    x, y = point.get("x"), point.get("y")
    return bool(
        all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
            for v in (x, y, position.x, position.y)
        )
        and x == position.x
        and y == position.y
    )
