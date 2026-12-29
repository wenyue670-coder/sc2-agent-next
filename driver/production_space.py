"""Bounded native placement checks for crowded Terran production areas."""

from math import floor, isfinite
from typing import Any


def worth_building(distance: Any, worker: Any, spot: Any) -> bool:
    return (
        isinstance(distance, (int, float))
        and not isinstance(distance, bool)
        and isfinite(distance)
        and (distance > 0 or distance == 0 and worker.position.distance_to_point2(spot) <= 0.5)
    )


def free_pad(bot: Any, spot: Any, pending: list[tuple[float, float]]) -> bool:
    # A 3x3 host and its 2x2 eastern socket must not consume another factory's future add-on.
    for b in getattr(bot, "structures", ()):
        if getattr(b, "is_flying", False) or getattr(b, "add_on_tag", 0):
            continue
        if getattr(getattr(b, "type_id", None), "name", "") not in {"BARRACKS", "FACTORY", "STARPORT"}:
            continue
        p = b.position
        if abs(p.x + 2.5 - spot.x) < 2.5 and abs(p.y - 0.5 - spot.y) < 2.5:
            return False
    return all(abs(x - spot.x) >= 5 or abs(y - spot.y) >= 3 for x, y in pending)


def bases(bot: Any, near: Any) -> list[Any]:
    halls = [h.position for h in getattr(bot, "townhalls", ()) if h.is_ready and not h.is_flying]
    return sorted(halls, key=near.distance_to_point2)[:3]


def candidates(
    bot: Any,
    base: Any,
    blocked: dict[tuple[float, float], float],
    pending: list[tuple[float, float]],
    offset: int,
    *,
    depot: bool = False,
) -> list[Any]:
    mineral = [m.position for m in getattr(bot, "mineral_field", ()) if m.position.distance_to_point2(base) < 13]
    enemies = [u.position for u in getattr(bot, "enemy_units", ()) if u.position.distance_to_point2(base) < 30]
    result = []
    delta = 0.0 if depot else 0.5
    x0, y0 = floor(base.x) + delta - base.x, floor(base.y) + delta - base.y
    limit = 19 if offset >= 2 or depot else 15
    # Rotate the four half-tile lattice parities. The ordinary SDK search skips every other tile.
    for dx in range(-limit + offset % 2, limit + 1, 2):
        for dy in range(-limit + (offset // 2) % 2, limit + 1, 2):
            radius = dx * dx + dy * dy
            if not 30 <= radius <= limit * limit:
                continue
            spot = base.offset((dx + x0, dy + y0))
            if (spot.x, spot.y) in blocked or (not depot and not free_pad(bot, spot, pending)):
                continue
            if any(spot.distance_to_point2(p) < 12 for p in enemies):
                continue
            # Leave both the mineral line and the route between the workers and the hall free.
            if any(
                spot.distance_to_point2(q) < 4
                or (spot.x - (q.x + base.x) / 2) ** 2 + (spot.y - (q.y + base.y) / 2) ** 2 < 12
                for q in mineral
            ):
                continue
            result.append(spot)
    return result


async def overflow(
    bot: Any,
    worker: Any,
    kind: Any,
    anchors: list[Any],
    blocked: dict[tuple[float, float], float],
    pending: list[tuple[float, float]],
    offset: int,
) -> Any:
    from sc2.ids.ability_id import AbilityId

    for base in anchors:
        sites = candidates(bot, base, blocked, pending, offset)
        if not sites:
            continue
        host = await bot.can_place(kind, sites)
        legal = [p for p, ok in zip(sites, host, strict=True) if ok]
        if not legal:
            continue
        fitted = await bot.can_place(AbilityId.TERRANBUILD_SUPPLYDEPOT, [p.offset((2.5, -0.5)) for p in legal])
        ready = sorted(
            [p for p, ok in zip(legal, fitted, strict=True) if ok],
            key=lambda p: p.distance_to_point2(base) + 0.35 * p.distance_to_point2(worker.position),
        )[:28]
        if not ready:
            continue
        paths = await bot.client.query_pathings([(worker, p) for p in ready])
        scored = [
            (d + 0.5 * p.distance_to_point2(base), p)
            for p, d in zip(ready, paths, strict=True)
            if worth_building(d, worker, p) and d <= 55
        ]
        if scored:
            return min(scored, key=lambda pair: pair[0])[1]
    return None
