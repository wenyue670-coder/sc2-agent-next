"""Bound short formation moves to the safer legs of an active flank."""

from typing import Any

from game import GameState, Point2, UnitInstance

from .approach_route import path
from .battle_objectives import position_visible_now
from .fire_zones import Zone, exposure, observed
from .threats import visible


def safe_step(start: Point2, end: Point2, zones: list[Zone]) -> bool:
    """Avoid pulling a straggler across a firing lane or locking a unit into a new threat."""
    gap = start.distance(end)
    if not 2.8 < gap <= 17:
        return False
    before = exposure(start, zones)
    if exposure(end, zones) > min(2.0, before + 0.5):
        return False
    samples = int(gap) + 1
    for i in range(1, samples):
        p = Point2(start.x + (end.x - start.x) * i / samples, start.y + (end.y - start.y) * i / samples)
        if exposure(p, zones) > max(1.0, before + 0.3):
            return False
    return True


def turn(
    w: GameState,
    front: list[UnitInstance],
    step: Point2,
    moves: dict[str, tuple[str, Point2]],
    protected: set[str],
    memory: dict[str, Any],
) -> None:
    """Let a covering element fire while the body rounds the corner. Never preempt a dodge."""
    n = len(front) // 2
    center = Point2(sorted(u.pos.x for u in front)[n], sorted(u.pos.y for u in front)[n])
    zones = observed(w, center, step)
    now = w.game_time
    last = memory.get("turn", {})
    locks = memory["turn"] = {}
    units = sorted(front, key=lambda u: (-exposure(u.pos, zones), u.unit_ref))
    covering = 0
    for u in units:
        ref = u.unit_ref
        if ref in protected or ref in moves and moves[ref][0] in {"dodge", "bypass", "spread"}:
            continue
        if not safe_step(u.pos, step, zones):
            continue
        if (
            covering < len(front) // 4
            and exposure(u.pos, zones) >= 1
            and u.combat
            and (u.combat.cooldown_loops or 0) < 3
        ):
            covering += 1
            continue
        if (
            ref in last
            and last[ref][0] == list(step)
            and 0 <= now - last[ref][1] < 1.1
            and u.orders
            and "MOVE" in str(u.orders[0].get("ability", "")).upper()
        ):
            locks[ref] = last[ref]
            moves.pop(ref, None)
            protected.add(ref)
            continue
        moves[ref] = ("flank", step)
        locks[ref] = (list(step), now)


def unsafe_contact(front: list[UnitInstance], strength: float, enemy: float, pressure: float) -> bool:
    return strength * 1.2 < enemy or pressure >= 5 and sum(u.hp_ratio for u in front) < len(front) * 0.55


def formation_warning(start: Point2, goal: Point2, zones: list[Zone]) -> dict[str, Any]:
    """A dense rifle line can catch the near edge of the column before the center reaches it."""
    gap = start.distance(goal)
    if len(zones) < 5 or gap < 16:
        return {}
    for n in range(6, 27, 2):
        if n >= gap:
            break
        p = Point2(start.x + (goal.x - start.x) * n / gap, start.y + (goal.y - start.y) * n / gap)
        hits = [z for z in zones if p.distance(z.center) < z.reach + 2]
        value = exposure(p, hits)
        if len(hits) >= 5 and value >= 4 and any(p.distance(z.center) <= z.reach for z in hits):
            return dict(
                reason="formation", ahead=n, point=list(p), pressure=round(value, 2), sources=[z.name for z in hits]
            )
    return {}


def clearing(
    w: GameState, center: Point2, info: dict[str, Any], memory: dict[str, Any], own: float, enemy: float
) -> bool:
    """Finish a short safe turn away from distant pressure. Damage and predicted breaks remain vetoes."""
    now = w.game_time
    route = memory.get("maneuver", {}).get("route")
    if not route or not info.get("turn") or enemy > own * 1.55 or now - memory.get("_pursuit_damage_at", -100) < 2:
        return False
    if not 0 <= now - route["start"] <= 4:
        return False
    step = Point2(*info["leg"])
    zones = observed(w, center, step)
    if not zones or exposure(center, zones) > 0 or not safe_step(center, step, zones):
        return False
    if any(
        u.owner > 0
        and u.hp > 0
        and u.combat
        and u.combat.ground_dps > 0
        and u.pos.distance(center) < max(9.0, u.combat.ground_range + 3)
        and visible(w, u.pos)
        for u in w.units
    ):
        return False
    return (
        min(step.distance(z.center) - z.reach for z in zones)
        > min(center.distance(z.center) - z.reach for z in zones) + 1
    )


def refresh(route: dict[str, Any], w: GameState, tactical: Any, center: Point2, info: dict[str, Any]) -> None:
    """Replace a stale dogleg with a cheaper route to the same objective. One retry per stall."""
    now = w.game_time
    if route["kind"] != "flank" or not route["legs"] or now < route.get("recheck", route["start"] + 6):
        return
    route["recheck"] = now + 4
    goal = Point2(*route["goal"])
    legs = [Point2(*q) for q in route["legs"]]

    def cost(points: list[Point2]) -> float:
        return sum(a.distance(b) for a, b in zip([center, *points[:-1]], points, strict=True))

    old = cost(legs)
    stuck = now - route["progress"] >= 4.5
    if not stuck and (old < center.distance(goal) * 1.22 or route.get("shortened", 0) >= 2):
        return
    zones = observed(w, center, goal)
    if exposure(center, zones) > 1 or any(
        u.owner > 0
        and u.hp > 0
        and u.combat
        and u.combat.ground_dps > 0
        and u.pos.distance(center) < max(8, u.combat.ground_range + 2)
        and visible(w, u.pos)
        for u in w.units
    ):
        return
    entry = route.get("danger")
    if entry and not position_visible_now(w, Point2(*entry)):
        # An unseen crossing is a routing cost only, never a new contact.
        zones.append(Zone(Point2(*entry), 9, True, "previous_crossing"))
    reroute = path(tactical, center, goal, [Zone(z.center, z.reach + 2, z.heavy, z.name) for z in zones])
    if not reroute or reroute[-1].distance(goal) > legs[-1].distance(goal) + 0.01:
        return
    while len(reroute) > 1 and center.distance(reroute[0]) <= 3.5:
        reroute.pop(0)
    if any(exposure(q, zones) >= 1 for q in reroute) or not safe_step(center, reroute[0], zones):
        return
    length = cost(reroute)
    if stuck:
        if route.get("recovered") or length > old * 1.2 or reroute[0].distance(legs[0]) < 3:
            return
        route["recovered"] = True
    elif length > old - 6:
        return
    route.update(
        legs=[list(q) for q in reroute],
        best=center.distance(reroute[0]),
        progress=now,
        shortened=route.get("shortened", 0) + 1,
    )
    info["replanned"] = dict(old=round(old, 1), new=round(length, 1), stalled=stuck)


def stalled(route: dict[str, Any], now: float, center: Point2, coordinated: bool) -> bool:
    """Allow one short approach around terrain. Neither standing still nor oscillation earns more time."""
    elapsed = now - float(route["progress"])
    if not coordinated or route["kind"] != "flank" or not route["legs"]:
        return elapsed >= 9
    leg = route["legs"][0]
    gap = center.distance(Point2(*leg))
    sample = route.get("distance_sample")
    if not sample or sample[0] != leg or elapsed < 1:
        route["distance_sample"] = (leg, now, gap)
        route.pop("closing_at", None)
    elif now - sample[1] >= 1:
        if gap < sample[2] - 1.2:
            route["closing_at"] = now
        route["distance_sample"] = (leg, now, gap)
    if elapsed < 9:
        return False
    if not route.get("extension_used") and now - route.get("closing_at", -100) < 1.25 and elapsed < 10:
        route.update(extension_used=True, extension_until=now + 5)
    return now >= float(route.get("extension_until", 0))


def deadline(route: dict[str, Any]) -> int:
    # Only a column that has physically reached multiple waypoints earns more time.
    if route.get("early"):
        return 68
    if route["kind"] == "flank" and route.get("passed", 0) >= 3:
        return 60
    return 42
