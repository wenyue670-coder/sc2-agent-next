"""Fallback positions for an overrun perimeter and close protection of real batteries."""

from typing import Any

from game import GameState, Point2, UnitInstance

from .threats import BLAST, SIEGED, kind


def clear_cells(tactical: Any, w: GameState, base: Point2, radius: float) -> list[Point2]:
    occupied = [
        b.placement.center
        for b in w.buildings
        if b.hp > 0 and b.placement.center and b.placement.center.distance(base) < radius + 4
    ]
    return [
        p
        for p in tactical.reachable_search_cells
        if p.distance(base) <= radius
        and all(p.distance(b) >= 2.3 for b in occupied)
        and all(p.distance(q) > r + 1.5 for _, q, r in w.hazards)
    ]


def margin(p: Point2, foes: list[UnitInstance]) -> float:
    return min((p.distance(u.pos) - max(2.0, u.combat.ground_range if u.combat else 0) for u in foes), default=99.0)


def rear(tactical: Any, w: GameState, base: Point2, bases: list[Point2], foes: list[UnitInstance]) -> dict[str, Any]:
    """Prefer the nearest intact sheltered base. At the last hall use its far side."""
    shelters = [q for q in bases if 13 <= q.distance(base) <= 54 and margin(q, foes) >= 10]
    for hall in sorted(shelters, key=base.distance) + [base]:
        cells = clear_cells(tactical, w, hall, 16)
        candidates = [
            q
            for q in cells
            if 4 <= q.distance(hall) <= (9 if hall != base else 16) and q.distance(base) >= 9 and margin(q, foes) >= 4
        ]
        if not candidates:
            continue
        # Keep the second line near production. Do not chase moving enemies with the anchor.
        origin = max(candidates, key=lambda q: min(margin(q, foes), 12) - 0.25 * q.distance(base))
        return formation(origin, hall, foes, cells)
    return {}


def formation(origin: Point2, hall: Point2, foes: list[UnitInstance], cells: list[Point2]) -> dict[str, Any]:
    attack = min(foes, key=lambda u: origin.distance(u.pos)).pos
    gap = origin.distance(attack)
    dx, dy = (attack.x - origin.x) / gap, (attack.y - origin.y) / gap
    safe = [p for p in cells if p.distance(origin) < 7 and margin(p, foes) >= 3]

    def slot(a: float, b: float) -> list[float]:
        point = Point2(origin.x + dx * a - dy * b, origin.y + dy * a + dx * b)
        tile = min(safe, key=point.distance)
        return list(tile)

    return dict(
        hall=list(hall),
        rally=list(origin),
        tanks=[slot(-2, j) for j in (-2, 2, -4, 4)],
        screen=[slot(2, j) for j in (-3, 0, 3)],
    )


def fallback(
    line: dict[str, Any],
    tactical: Any,
    w: GameState,
    base: Point2,
    bases: list[Point2],
    hostiles: list[UnitInstance],
    soldiers: list[UnitInstance],
    tanks: list[UnitInstance],
    defend: bool,
) -> dict[str, Any]:
    now = w.game_time
    old: dict[str, Any] = line.get("fall", {})
    if old and (old["base"] != list(base) or Point2(*old["hall"]) not in bases or now < old["start"]):
        line.pop("fall")
        old = {}
    if not defend:
        line.pop("fall", None)
        return {}
    nearby = [u for u in hostiles if u.pos.distance(base) < 21 and kind(u) not in {"scv", "drone", "probe"}]
    pressure = sum((2.4 if kind(u) in BLAST else 1) * (0.5 + 0.5 * u.hp_ratio) for u in nearby)
    relief_point = Point2(*old["approach"]) if old.get("approach") else base
    support = Point2(*old["rally"]) if old else base
    defenders = sum(
        (1.45 if u.type_ref == "terran/marauder" else 1) * (0.4 + 0.6 * u.hp_ratio)
        for u in soldiers
        if u.pos.distance(base) < 19 or u.pos.distance(support) < 8 or u.pos.distance(relief_point) < 8
    )
    ground_share = sum(not u.combat or not u.combat.flying for u in nearby) / max(len(nearby), 1)
    defenders += ground_share * sum(
        (3 if u.type_ref in SIEGED else 1.5) * u.hp_ratio
        for u in tanks
        if u.pos.distance(base) < 17 or u.pos.distance(support) < 9
    )
    urgent = pressure >= 12 and margin(base, nearby) < 14
    broken = (
        len(nearby) >= 4
        and pressure >= 6
        and pressure > defenders * (1.2 if urgent else 1.45)
        and (urgent or margin(base, nearby) < 11)
    )
    if old:
        rally = Point2(*old["rally"])
        if broken:
            old["last"] = now
        if margin(rally, hostiles) < 1 or any(rally.distance(q) <= r + 1.5 for _, q, r in w.hazards):
            line.pop("fall")
        elif now - old["last"] < 4 and (now - old["start"] < 3 or pressure > defenders * 0.85):
            return old
        else:
            line.pop("fall")
            return {}
    if not broken or now < line.get("retry_fall", 0):
        return {}
    points = rear(tactical, w, base, bases, hostiles)
    if points:
        points.update(start=now, last=now, base=list(base))
        line["fall"] = points
    else:
        line["retry_fall"] = now + 1
    return points


def protect(
    line: dict[str, Any],
    tactical: Any,
    w: GameState,
    infantry: list[UnitInstance],
    tanks: list[UnitInstance],
    foes: list[UnitInstance],
    direction: Point2,
    jobs: dict[str, tuple[str, list[float]]],
) -> None:
    """Match one escort per tank before assigning seconds. Keep a stable pair while it is close."""
    hall = Point2(*line["base"])
    anchors = [
        u
        for u in tanks
        if u.unit_ref in line["holders"]
        and u.pos.distance(hall) < 18
        and (u.type_ref in SIEGED or u.pos.distance(Point2(*line["holders"][u.unit_ref])) <= 3.5)
    ]
    eligible = [
        u
        for u in infantry
        if u.hp_ratio >= 0.4
        and u.pos.distance(hall) < 24
        and (line["phase"] != "watch" or u.unit_ref in line["guards"])
    ]
    previous = line.get("pairs", {})
    pairs: dict[str, str] = {}
    line["pairs"] = pairs
    if not anchors or not eligible:
        return
    if line.get("cover_base") != list(hall) or w.game_time >= line.get("cover_until", 0):
        line["cover_cells"] = [list(p) for p in clear_cells(tactical, w, hall, 23)]
        line.update(cover_base=list(hall), cover_until=w.game_time + 2)
    cells = [Point2(*q) for q in line["cover_cells"]]
    budget = len(eligible) if line["phase"] == "watch" else max(1, len(eligible) // 2)
    for flank in (-1, 1):
        for tank in anchors:
            if len(pairs) >= budget:
                return
            origin = tank.pos
            nearest = min(foes, key=lambda u: origin.distance(u.pos), default=None)
            toward = nearest.pos if nearest else direction
            gap = max(1.0, origin.distance(toward))
            dx, dy = (toward.x - origin.x) / gap, (toward.y - origin.y) / gap
            point = Point2(origin.x + dx * 3 - dy * flank * 2, origin.y + dy * 3 + dx * flank * 2)
            target = min(
                (
                    p
                    for p in cells
                    if 1.6 <= p.distance(origin) <= 5.5 and all(p.distance(q) > r + 1.5 for _, q, r in w.hazards)
                ),
                key=point.distance,
                default=None,
            )
            if target is None:
                continue
            unit = min(
                (u for u in eligible if u.unit_ref not in pairs and u.pos.distance(origin) < 16),
                key=lambda u: (
                    u.pos.distance(target) - 3 * (previous.get(u.unit_ref) == tank.unit_ref) - u.hp_ratio,
                    u.unit_ref,
                ),
                default=None,
            )
            if unit:
                pairs[unit.unit_ref] = tank.unit_ref
                jobs[unit.unit_ref] = ("guard", list(target))


def relief(
    tactical: Any,
    w: GameState,
    fall: dict[str, Any],
    units: list[UnitInstance],
    foes: list[UnitInstance],
    jobs: dict[str, tuple[str, list[float]]],
) -> None:
    """Keep incoming troops armed. Form up on their own side of a contested base."""
    rally = Point2(*fall["rally"])
    base = Point2(*fall["base"])
    prev = set(fall.get("column", ()))
    incoming = [
        u
        for u in units
        if (
            u.pos.distance(base) > 19
            and u.pos.distance(rally) > 16
            or u.unit_ref in prev
            and u.pos.distance(base) > 14
            and u.pos.distance(rally) > 9
        )
    ]
    fall["column"] = [u.unit_ref for u in incoming]
    if not incoming:
        fall.pop("approach", None)
        return
    mid = len(incoming) // 2
    body = Point2(sorted(u.pos.x for u in incoming)[mid], sorted(u.pos.y for u in incoming)[mid])
    # Do not send a distant reinforcement column through a visible enemy army unarmed.
    if "approach" not in fall or w.game_time >= fall["next_check"]:
        previous = Point2(*fall.get("approach", fall["rally"]))
        fall.update(approach=list(rally), next_check=w.game_time + 2)
        dx, dy = body.x - rally.x, body.y - rally.y
        length = max(1.0, body.distance(rally))

        def blocks(p: Point2) -> bool:
            along = ((p.x - rally.x) * dx + (p.y - rally.y) * dy) / length
            cross = abs((p.x - rally.x) * dy - (p.y - rally.y) * dx) / length
            return 0 < along < length and cross < 9

        if sum(blocks(u.pos) for u in foes) >= 3:
            options = (
                [previous]
                if previous != rally
                and previous.distance(body) <= 12
                and margin(previous, foes) >= 3
                and all(previous.distance(q) > r + 1.5 for _, q, r in w.hazards)
                else [
                    p
                    for p in clear_cells(tactical, w, base, 27)
                    if p.distance(base) >= 20 and p.distance(body) < body.distance(base) - 5 and margin(p, foes) > 4
                ]
            )
            if options:
                best = min(options, key=lambda p: p.distance(body) + 1.15 * p.distance(rally))
                fall["approach"] = list(best)
    station = Point2(*fall["approach"])
    for u in incoming:
        point = fall["approach"] if u.pos.distance(station) < u.pos.distance(rally) else fall["rally"]
        jobs[u.unit_ref] = ("relief", point)
