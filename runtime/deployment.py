"""Small, time-bounded formation adjustments made before the line commits."""

from math import hypot
from typing import Any

from game import GameState, Point2, UnitInstance

from .engagement import opponents
from .threats import BLAST, SIEGED, TANK, Zone, hazards, kind, ranged


def cell(grid: Any, p: Point2, step: int) -> float | None:
    if min(p.x, p.y) < 0:
        return None
    x, y = round(p.x / step), round(p.y / step)
    if (
        not isinstance(grid, list)
        or not 0 <= y < len(grid)
        or not isinstance(grid[y], list)
        or not 0 <= x < len(grid[y])
    ):
        return None
    value = grid[y][x]
    return float(value) if isinstance(value, (int, float)) else None


def landing(
    u: UnitInstance,
    source: Point2,
    world: GameState,
    geometry: dict[str, Any],
    zones: list[Zone],
    others: list[Point2],
    length: float,
    side: float,
    urgent: bool,
    flank: bool = False,
) -> Point2 | None:
    step, grid = geometry.get("pathing_step"), geometry.get("pathing")
    if not grid or not isinstance(step, int) or step <= 0:
        return None
    o = u.pos
    dx, dy = o.x - source.x, o.y - source.y
    norm = hypot(dx, dy)
    if norm < 0.1:
        dx, dy, norm = 1.0, 0.0, 1.0
    height = geometry.get("height")
    initial = cell(height, o, step)
    options = []
    arc: tuple[tuple[float, float], ...] = ((1.0, 0.0), (0.74, 0.67), (0.74, -0.67), (0.23, 0.97), (0.23, -0.97))
    if flank:
        arc = ((0.08, 1.0), (0.08, -1.0), (0.4, 0.92), (0.4, -0.92))
    for a, b in arc:
        x = (a * dx - b * dy) * length / norm
        y = (b * dx + a * dy) * length / norm
        end = Point2(o.x + x, o.y + y)
        if any(cell(grid, Point2(o.x + x * t, o.y + y * t), step) != 1 for t in (0.25, 0.5, 0.75, 1.0)):
            continue
        h = cell(height, end, step)
        if initial is not None and h is not None and abs(initial - h) > 10:
            continue
        if any(r.placement.center and end.distance(r.placement.center) < 2 for r in world.buildings):
            continue
        if any(end.distance(p) < min(radius + 0.7, o.distance(p) + 0.15) for _, p, radius in zones):
            continue
        if flank and any(
            Point2(o.x + t * x, o.y + t * y).distance(p) < rad + 0.6 for _, p, rad in zones for t in (0.25, 0.5, 0.75)
        ):
            continue
        if not urgent and not any(end.distance(p) < 5.5 for p in others):
            continue
        spacing = min((end.distance(p) for p in others), default=2.0)
        score = min(2.0, spacing) + b * side * (0.35 if urgent else 1.25) + a * (2.2 if urgent else 0.25)
        if urgent:
            score += min((min(1.0, end.distance(p) - rad - 0.65) for _, p, rad in zones), default=0.0)
        options.append((score, end))
    return max(options, key=lambda x: x[0])[1] if options else None


def deploy(
    world: GameState,
    front: list[UnitInstance],
    arsenal: dict[str, Any],
    geometry: dict[str, Any],
    memory: dict[str, Any],
    defense: bool,
    goal: Point2 | None = None,
) -> dict[str, tuple[str, Point2]]:
    now = world.game_time
    if not front or now < memory.get("check", 0):
        return {}
    memory["check"] = now + 0.28
    timers = memory["timers"] = {r: v for r, v in memory.get("timers", {}).items() if now < v[0]}
    n = len(front) // 2
    center = Point2(sorted(u.pos.x for u in front)[n], sorted(u.pos.y for u in front)[n])
    zones = hazards(world)
    foes = opponents(world, center)
    threats = [e for e in foes if ranged(e) or kind(e) in BLAST]
    if not (zones or threats or len(foes) >= 3):
        return {}
    targets = [e for e in foes if e.combat and not e.combat.flying]
    tanks = [
        u
        for u in world.units
        if u.owner == 0
        and u.unit_ref in arsenal.get("free_tanks", ())
        and u.type_ref in SIEGED | {TANK}
        and u.pos.distance(center) <= 16
    ]
    deployed = [u for u in tanks if u.type_ref in SIEGED]
    source = min(targets or threats, key=lambda e: center.distance(e.pos), default=None)
    splash = any(kind(e) in BLAST and center.distance(e.pos) < 17 for e in threats)
    gap = center.distance(source.pos) if source else 100
    wait = False
    if source and tanks and targets and gap > 6 and not defense:
        behind = min(t.pos.distance(source.pos) for t in tanks) - gap
        if behind > 5 or (not deployed and gap < 16 and threats):
            if now - memory.get("window", -100) >= 12:
                memory["window"] = now
            wait = now - memory["window"] < 3.5
    if not (wait or zones or splash):
        return {}
    result: dict[str, tuple[str, Point2]] = {}
    positions = {u.unit_ref: u.pos for u in front}

    # Always let units in an imminent impact zone break ranks. Else keep a firing majority.
    def priority(u: UnitInstance) -> float:
        return min((u.pos.distance(p) - radius for _, p, radius in zones), default=100)

    limit = max(1, len(front) // (5 if defense else 3))
    for i, u in enumerate(
        sorted(front, key=lambda u: (priority(u), u.pos.distance(source.pos) if source else 0, u.unit_ref))
    ):
        ref = u.unit_ref
        danger = [z for z in zones if u.pos.distance(z[1]) < z[2] + 0.6]
        urgent = bool(danger)
        if ref in timers and (not urgent or timers[ref][1]):
            continue
        crossing = intercept(u.pos, goal, zones) if not urgent and not defense else None
        if not urgent and not crossing and (len(result) >= limit or not source or u.pos.distance(center) > 9):
            continue
        side = 1.0 if i % 2 else -1.0
        if urgent:
            name, origin, radius = min(danger, key=lambda z: u.pos.distance(z[1]) - z[2])
            distance = min(6.65, max(1.65, radius + 1.3 - u.pos.distance(origin)))
            role = "dodge"
        elif crossing and goal:
            role = "bypass"
            origin = crossing
            distance = 3.6
            sign = (u.pos.x - origin.x) * (goal.y - origin.y) - (u.pos.y - origin.y) * (goal.x - origin.x)
            if abs(sign) > 0.1:
                side = 1.0 if sign > 0 else -1.0
        elif source:
            origin = source.pos
            if u.pos.distance(origin) < 5.5 and u.combat and (u.combat.cooldown_loops or 0) < 3:
                continue
            if splash and sum(u.pos.distance(p) < 1.65 for p in positions.values()) >= 3:
                role = "spread"
                distance = 2.1
            elif wait and u.pos.distance(origin) <= gap + 0.5:
                role = "stage"
                distance = 1.8
            else:
                continue
        else:
            continue
        point = landing(
            u,
            origin,
            world,
            geometry,
            zones,
            [p for r, p in positions.items() if r != ref],
            distance,
            side,
            urgent,
            role == "bypass",
        )
        if point:
            result[ref] = (role, point)
            positions[ref] = point
            timers[ref] = (now + (0.75 if urgent else 1.1 if role == "bypass" else 2.8), urgent)
    return result


def intercept(origin: Point2, goal: Point2 | None, zones: list[Zone]) -> Point2 | None:
    """Would the next short move cross into a persistent visible ground effect?"""
    if goal is None or not zones:
        return None
    dx, dy = goal.x - origin.x, goal.y - origin.y
    length = hypot(dx, dy)
    if length < 1:
        return None
    candidates = []
    for name, center, radius in zones:
        if radius < 1.5 or name in {"nova", "baneling"} or origin.distance(center) > radius + 4:
            continue
        forward = ((center.x - origin.x) * dx + (center.y - origin.y) * dy) / length
        if forward <= 0:
            continue
        t = min(length, 3.5, forward) / length
        if Point2(origin.x + t * dx, origin.y + t * dy).distance(center) < radius + 0.5:
            candidates.append(center)
    return min(candidates, key=origin.distance, default=None)
