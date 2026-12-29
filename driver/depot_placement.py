"""Bounded depot placement checks, not a cross-frame command commitment ledger."""

import logging
import math
from dataclasses import dataclass, field
from typing import Any

from game.events import Intent

from .production_space import bases, candidates

logger = logging.getLogger(__name__)


def _trim[K, V](table: dict[K, V]) -> None:
    while len(table) > 128:
        table.pop(next(iter(table)))


def _builder_start(bot: Any, worker: Any) -> dict[str, Any] | None:
    # Harvesting can leave a worker inside an observed collision
    # radius. A path result can still be positive; do not replace its exit order.
    nearest = None
    for obstacle in [
        *getattr(bot, "structures", ()),
        *getattr(bot, "mineral_field", ()),
        *getattr(bot, "vespene_geyser", ()),
        *getattr(bot, "destructables", ()),
        *getattr(bot, "units", ()),
    ]:
        position = getattr(obstacle, "position", None)
        if position is None or getattr(obstacle, "tag", None) == worker.tag or getattr(obstacle, "is_flying", False):
            continue
        radius = float(getattr(obstacle, "radius", 0.0))
        clearance = worker.position.distance_to_point2(position) - radius - float(getattr(worker, "radius", 0.375))
        if nearest is None or clearance < nearest["clearance"]:
            nearest = {
                "obstacle_tag": getattr(obstacle, "tag", None),
                "position": [position.x, position.y],
                "radius": radius,
                "clearance": clearance,
            }
    return nearest


def _construction_space(bot: Any, worker: Any, point: Any) -> bool:
    # A path to the centre does not reserve room outside the future 2x2 footprint.
    # Avoid squeezing the builder between the new depot, resources and buildings.
    body = float(getattr(worker, "radius", 0.375))
    fixed = [
        *getattr(bot, "structures", ()),
        *getattr(bot, "mineral_field", ()),
        *getattr(bot, "vespene_geyser", ()),
        *getattr(bot, "destructables", ()),
    ]
    for obstacle in fixed:
        if getattr(obstacle, "is_flying", False):
            continue
        position = getattr(obstacle, "position", None)
        if position is not None and point.distance_to_point2(position) < 1 + float(obstacle.radius) + body + 0.25:
            return False
    for unit in getattr(bot, "units", ()):
        if getattr(unit, "is_flying", False):
            continue
        position = getattr(unit, "position", None)
        if (
            position is not None
            and max(abs(point.x - position.x), abs(point.y - position.y))
            <= 1 + float(getattr(unit, "radius", 0.375)) + 0.25
        ):
            return False
    return True


async def _reachable_sites(
    bot: Any, worker: Any, building: Any, positions: list[Any], failed: dict[Any, float]
) -> list[tuple[float, Any]]:
    placeable = await bot.can_place(building, positions)
    if len(placeable) != len(positions):
        raise ValueError("placement response length mismatch")
    candidates = [
        p
        for p, ok in zip(positions, placeable, strict=True)
        if ok and (int(worker.tag), p.x, p.y) not in failed and _construction_space(bot, worker, p)
    ]
    distances = await bot.client.query_pathings([(worker, p) for p in candidates]) if candidates else []
    if len(distances) != len(candidates):
        raise ValueError("pathing response length mismatch")
    return [
        (float(distance), point)
        for point, distance in zip(candidates, distances, strict=True)
        if isinstance(distance, (int, float))
        and not isinstance(distance, bool)
        and math.isfinite(distance)
        and (distance > 0 or (distance == 0 and worker.position.distance_to_point2(point) <= 0.5))
    ]


@dataclass(slots=True)
class _Retry:
    signature: tuple[int, int, int]
    failures: int = 0
    until: float = 0


@dataclass(slots=True)
class DepotPlacementGuard:
    _retry: dict[tuple[int, float, float], _Retry] = field(default_factory=dict)
    _failed_points: dict[tuple[int, float, float], float] = field(default_factory=dict)
    _issued: dict[int, dict[str, Any]] = field(default_factory=dict)
    _native_failures: dict[int, tuple[tuple[int, int], int]] = field(default_factory=dict)

    def _bound(self) -> None:
        _trim(self._retry)
        _trim(self._failed_points)
        _trim(self._issued)
        _trim(self._native_failures)

    def _fail(self, key: tuple[int, float, float], signature: tuple[int, int, int], now: float) -> None:
        retry = self._retry.get(key)
        if retry is None or retry.signature != signature:
            retry = self._retry[key] = _Retry(signature)
        retry.failures += 1
        # Three attempts in unchanged local circumstances, then wait for an actual
        # builder-position or observed-structure-count change. No tight infinite retry.
        retry.until = math.inf if retry.failures >= 3 else now + 5 * retry.failures
        self._bound()

    async def build(self, bot: Any, worker: Any, building: Any, near: Any, intent: Intent) -> None:
        now = float(bot.time)
        key = (int(worker.tag), float(near.x), float(near.y))
        signature = (math.floor(worker.position.x), math.floor(worker.position.y), len(bot.structures))
        native_failure = self._native_failures.get(key[0])
        if native_failure is not None:
            if native_failure[0] != signature[:2]:
                del self._native_failures[key[0]]
            elif native_failure[1] >= 3:
                return
        retry = self._retry.get(key)
        if retry is not None and retry.signature == signature and now < retry.until:
            return
        start = _builder_start(bot, worker)
        collecting = bool(getattr(worker, "is_collecting", False))
        if collecting and start is not None and start["clearance"] < -1 / 32:
            self._fail(key, signature, now)
            bot._report_apply_error(
                intent, "builder start overlaps observed ground footprint; bounded retry waits for movement"
            )
            return
        self._failed_points = {point: until for point, until in self._failed_points.items() if now < until}
        # Same bounded neighborhood as the old driver search, checked in two batched
        # native queries. Placement validity alone does not establish worker access.
        # Supply depots have a 2x2 footprint: native commands snap half-tile
        # centres to integer centres. Query exactly the site the engine will use.
        anchor = near.offset((math.floor(near.x + 0.5) - near.x, math.floor(near.y + 0.5) - near.y))
        positions = [anchor.offset((x, y)) for x in range(-8, 9, 2) for y in range(-8, 9, 2)]
        # Keep production sockets free until the add-on appears.
        pads = [
            (b.position.x + 2.5, b.position.y - 0.5)
            for b in bot.structures
            if intent.reason == "macro"
            and getattr(getattr(b, "type_id", None), "name", "") in {"FACTORY", "BARRACKS", "STARPORT"}
            and not getattr(b, "is_flying", False)
            and not getattr(b, "add_on_tag", 0)
        ]

        def clear(points: list[Any]) -> list[Any]:
            return [pt for pt in points if not any(abs(pt.x - x) < 2 and abs(pt.y - y) < 2 for x, y in pads)]

        reachable = await _reachable_sites(bot, worker, building, clear(positions), self._failed_points)
        search_stage = "primary"
        if not reachable:
            # Fill the parity holes inside the SAME +/-8 neighborhood; never guess beyond it.
            offsets = [(x, y) for x in range(-8, 9) for y in range(-8, 9) if x % 2 or y % 2]
            offsets.sort(key=lambda xy: (xy[0] * xy[0] + xy[1] * xy[1], xy[0], xy[1]))
            reachable = await _reachable_sites(
                bot, worker, building, clear([anchor.offset(xy) for xy in offsets]), self._failed_points
            )
            search_stage = "infill"
        if not reachable and intent.reason == "macro":
            # A dense late-game main can exhaust the inner 17x17 square.
            # Automatic placement only: include odd coordinates in the outer disk, keeping all
            # clearance, pathing and retry checks. Never move a manual target.
            ring = [
                anchor.offset((x, y))
                for x in range(-12, 13)
                for y in range(-12, 13)
                if max(abs(x), abs(y)) > 8 and x * x + y * y <= 12 * 12
            ]
            reachable = await _reachable_sites(bot, worker, building, clear(ring), self._failed_points)
            search_stage = "outer"
        if not reachable and intent.reason == "macro":
            for hall in bases(bot, near):
                sites = clear(candidates(bot, hall, {}, [], int(now // 5), depot=True))
                if not sites:
                    continue
                fits = await _reachable_sites(bot, worker, building, sites, self._failed_points)
                reachable = [(d, p) for d, p in fits if d <= 55]
                if reachable:
                    search_stage = "other_base" if hall.distance_to_point2(near) > 12 else "perimeter"
                    break
        if not reachable:
            self._fail(key, signature, now)
            bot._report_apply_error(
                intent, "no placeable reachable depot site; bounded retry waits for local conditions"
            )
            return
        distance, point = min(
            reachable, key=lambda pair: (pair[0], pair[1].distance_to_point2(near), pair[1].x, pair[1].y)
        )
        self._issued[key[0]] = {
            "search_stage": search_stage,
            "issued_game_time": now,
            "requested_target": [near.x, near.y],
            "placement": [point.x, point.y],
            "builder_position": [worker.position.x, worker.position.y],
            "pathing_distance": distance,
            "pathing_origin": "unit_tag",
            "builder_start": start,
            "builder_was_collecting": collecting,
            "signature": signature,
        }
        self._bound()
        logger.info("depot placement issued: %s", self._issued[key[0]])
        worker.build(building, point)

    def native_error(self, error: Any, now: float) -> dict[str, Any]:
        ability = getattr(error, "ability_id", None)
        if getattr(ability, "value", ability) != 319:
            return {}
        tag = int(getattr(error, "unit_tag", 0))
        context = self._issued.get(tag)
        if context is None or not 0 <= now - context["issued_game_time"] <= 30:
            return {"depot_placement_context": None}
        result = getattr(error, "result", None)
        if getattr(result, "value", result) == 208:
            body = context["signature"][:2]
            previous = self._native_failures.get(tag)
            count = previous[1] if previous is not None and previous[0] == body else 0
            self._native_failures[tag] = (body, count + 1)
            point, near = context["placement"], context["requested_target"]
            self._failed_points[(tag, point[0], point[1])] = now + 30
            self._fail((tag, near[0], near[1]), context["signature"], now)
        return {"depot_placement_context": dict(context)}
