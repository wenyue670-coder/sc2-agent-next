"""Approximate overlapping ground coverage using current observations only."""

from dataclasses import dataclass
from math import hypot

from game import GameState, Point2

from .threats import BLAST, REACH, kind, visible


@dataclass(frozen=True, slots=True)
class Zone:
    center: Point2
    reach: float
    heavy: bool
    name: str


def observed(w: GameState, center: Point2, goal: Point2) -> list[Zone]:
    result = []
    for u in w.units:
        if u.owner <= 0 or u.hp <= 0 or not u.combat or not visible(w, u.pos):
            continue
        if min(center.distance(u.pos), goal.distance(u.pos)) > 40:
            continue
        name = kind(u)
        if name == "liberatorag" and any(k.startswith("LIBERATOR") for k, _, _ in w.hazards):
            continue
        reach = max(float(REACH.get(name, 0)), u.combat.ground_range if u.combat.ground_dps else 0.0)
        if reach >= 5 and name not in {"scv", "drone", "probe"}:
            result.append(Zone(u.pos, reach + 1.5, name in BLAST or reach >= 9, name))
    for b in w.buildings:
        p = b.placement.center
        if b.owner > 0 and p and b.hp > 0 and b.combat and b.combat.ground_dps > 0 and visible(w, p):
            result.append(Zone(p, b.combat.ground_range + 1, True, b.type_ref))
    for label, p, r in w.hazards:
        if r < 1.5 or label == "LURKERMP":
            continue
        if not any(
            z.name.startswith("LIBERATOR") and label.startswith("LIBERATOR") and z.center.distance(p) < 1
            for z in result
        ):
            result.append(Zone(p, r + 1.2, True, label))
    return sorted(result, key=lambda z: (not z.heavy, center.distance(z.center)))[:32]


def exposure(p: Point2, zones: list[Zone]) -> float:
    value = 0.0
    for z in zones:
        d = p.distance(z.center)
        if d < z.reach + 2:
            value += (3.0 if z.heavy else 1.0) * min(1.0, (z.reach + 2 - d) / 2)
    return value


def intersection(p: Point2, zones: list[Zone]) -> str:
    hit = [z for z in zones if p.distance(z.center) <= z.reach]
    heavy = sum(z.heavy for z in hit)
    if len(hit) < 2 or not heavy and len(hit) < 4:
        return ""
    # A broad firing angle distinguishes flanking fire from a concentrated battery.
    for i, a in enumerate(hit):
        ax, ay = a.center.x - p.x, a.center.y - p.y
        for b in hit[i + 1 :]:
            bx, by = b.center.x - p.x, b.center.y - p.y
            scale = hypot(ax, ay) * hypot(bx, by)
            if scale > 1 and ax * bx + ay * by < 0.61 * scale and (heavy or len(hit) >= 5):
                return "crossfire"
    return "battery" if heavy >= 2 or (heavy and len(hit) >= 4) else ""


def corridor(start: Point2, goal: Point2, zones: list[Zone]) -> dict:
    if len(zones) < 2:
        return {}
    gap = max(0.01, start.distance(goal))
    for n in range(0, 27, 2):
        t = min(n / gap, 1.0)
        p = Point2(start.x + (goal.x - start.x) * t, start.y + (goal.y - start.y) * t)
        reason = intersection(p, zones)
        if reason:
            return dict(
                reason=reason,
                ahead=round(gap * t, 1),
                point=list(p),
                pressure=round(exposure(p, zones), 2),
                sources=[z.name for z in zones if p.distance(z.center) <= z.reach],
            )
        if t == 1:
            break
    return {}
