"""Attack routes belong to one push. Known danger can change a lane, never prove a base."""

from collections.abc import Callable
from typing import Any

from game import GameState, Point2, UnitInstance

from .approach_route import path
from .battle_objectives import position_visible_now
from .engagement import dangerous
from .fire_zones import Zone, corridor, exposure, observed
from .flank import deadline, formation_warning, refresh, stalled, unsafe_contact


def choices(tactical: Any, home: Point2) -> list[Point2]:
    out: list[Point2] = []
    for name in ("resource_search_points", "search_points"):
        for p in getattr(tactical, name, ())[:96]:
            if isinstance(p, Point2) and p.distance(home) > 19 and all(p.distance(q) > 9 for q in out):
                out.append(p)
    return out


def sweep(
    record: dict[str, Any],
    world: GameState,
    tactical: Any,
    home: Point2,
    center: Point2,
    goal: Point2,
    front: list[UnitInstance],
    strength: float,
    danger: Callable[[Point2], float],
    info: dict[str, Any],
) -> Point2 | None:
    """Reopen economic sites after a bounded quiet dwell, even after the first search round."""
    now = world.game_time
    if (
        len(front) < 16
        or not world.map_layers.get("visibility")
        or center.distance(goal) > 14
        or not position_visible_now(world, goal)
    ):
        record.pop("quiet", None)
        return None
    idle = sum(not u.orders and u.pos.distance(center) < 16 for u in front)
    if idle < max(7, len(front) * 0.42) and info.get("objective_status") not in {"search_exhausted", "search_deferred"}:
        record.pop("quiet", None)
        return None
    if any(
        dangerous(u)
        and u.owner > 0
        and u.hp > 0
        and center.distance(u.pos) < 13
        and not u.type_ref.endswith(("/drone", "/probe", "/scv"))
        for u in world.units
    ):
        record.pop("quiet", None)
        return None
    if not record.get("quiet") or goal.distance(Point2(*record["quiet"][1])) > 5:
        record["quiet"] = (now, list(goal))
    waited = now - record["quiet"][0]
    if waited < 4 or now - record.get("swept", -100) < 10:
        return None
    options = choices(tactical, home)
    visits = [e for e in record.get("visits", []) if 0 <= now - e[0] < 70][-14:]
    workers = [
        u.pos for u in world.units if u.owner > 0 and u.hp > 0 and u.type_ref.endswith(("/drone", "/probe", "/scv"))
    ]
    sites = [
        b.placement.center
        for b in world.buildings
        if b.owner > 0 and b.hp > 0 and b.placement.center and position_visible_now(world, b.placement.center)
    ]
    if any(p.distance(center) < 11 for p in sites):
        return None
    resources = getattr(tactical, "resource_search_points", ())
    candidates = []
    for p in sites + options:
        known = p in sites
        if p.distance(center) < 10 or (not known and position_visible_now(world, p)) or strength < 1.6 * danger(p):
            continue
        if any(p.distance(Point2(*e[1])) < 10 for e in visits) and not known:
            continue
        score = p.distance(center) * 0.52 + danger(p) * 0.4 - 35 * (p in resources) - 90 * known
        if any(p.distance(u) < 16 for u in workers):
            score -= 54
        candidates.append((score, p))
    if not candidates:
        return None
    p = min(candidates, key=lambda item: item[0])[1]
    record.update(swept=now, visits=visits + [(now, list(goal)), (now, list(p))])
    record.pop("quiet", None)
    info.update(
        redirected=True,
        objective_status="sweep_visible" if p in sites else "sweep_recheck",
        sweep_idle=idle,
        waited=round(waited, 1),
    )
    return p


def alternative(
    memory: dict[str, Any],
    world: GameState,
    tactical: Any,
    home: Point2,
    center: Point2,
    goal: Point2,
    danger: Callable[[Point2], float],
    strength: float,
    zones: list[Zone],
) -> Point2 | None:
    sites = [Point2(*r["point"]) for r in memory.get("sites", {}).values() if world.game_time - r["at"] <= 35]
    minerals = getattr(tactical, "resource_search_points", ())
    avoided = memory.get("maneuver", {}).get("avoid", [])
    options = []
    early = any(z.name == "previous_crossing" for z in zones)
    for point in sites + list(minerals):
        if early and (
            point.distance(home) < 0.48 * goal.distance(home) or point.distance(goal) > center.distance(goal) * 0.92
        ):
            continue
        if (
            point.distance(home) < 24
            or point.distance(center) < 15
            or point.distance(goal) < 25
            or point not in sites
            and position_visible_now(world, point)
            or strength < 1.8 * danger(point)
            or exposure(point, zones) > 2
            or any(world.game_time - t < 60 and point.distance(Point2(*p)) < 16 for t, p in avoided)
        ):
            continue
        # Prefer a different bearing, not merely another point behind the same defenses.
        dx, dy = goal.x - center.x, goal.y - center.y
        dot = (dx * (point.x - center.x) + dy * (point.y - center.y)) / max(
            1.0, center.distance(goal) * center.distance(point)
        )
        if dot > (0.963 if early else 0.90):
            continue
        value = point.distance(center) + 0.35 * point.distance(goal) + 0.2 * danger(point) - 55 * (point in sites)
        options.append((value, point))
    return min(options, key=lambda x: x[0])[1] if options else None


def previous_lane(memory: dict[str, Any], world: GameState, center: Point2, goal: Point2) -> Zone | None:
    """Use one unsuccessful crossing as a routing cost, never as current fire or a target."""
    rec = memory["maneuver"]
    hint = rec.get("crossing")
    if not hint:
        return None
    p = Point2(*hint["point"])
    if not 0 <= world.game_time - hint["at"] <= 100 or position_visible_now(world, p):
        del rec["crossing"]
        return None
    if memory.get("attack_since", -1) <= hint["at"] or not hint.get("retreated"):
        return None
    gap = center.distance(goal)
    dx, dy = goal.x - center.x, goal.y - center.y
    ahead = ((p.x - center.x) * dx + (p.y - center.y) * dy) / max(gap, 1.0)
    if gap < 28 or not 16 < ahead < gap + 12:
        return None
    closest = Point2(center.x + dx * ahead / gap, center.y + dy * ahead / gap)
    if p.distance(closest) > 20:
        return None
    del rec["crossing"]
    return Zone(p, 14, True, "previous_crossing")


def continue_lane(
    memory: dict[str, Any],
    world: GameState,
    tactical: Any,
    home: Point2,
    center: Point2,
    goal: Point2,
    strength: float,
    danger: Callable[[Point2], float],
    zones: list[Zone],
    info: dict[str, Any],
) -> Point2 | None:
    """After a verified empty landing, advance to one of the next two objectives."""
    rec = memory["maneuver"]
    note = rec.get("follow")
    now = world.game_time
    if not note:
        return None
    origin = Point2(*note["at"])
    if not 0 <= now - note["since"] < 26 or center.distance(origin) > 13:
        rec.pop("follow", None)
        return None
    if now - note["since"] < 2 or not position_visible_now(world, origin) or now < note.get("check", 0):
        return None
    note["check"] = now + 2
    if any(dangerous(u) and u.owner > 0 and u.hp > 0 and center.distance(u.pos) < 16 for u in world.units):
        return None
    sites = [Point2(*b["point"]) for b in memory.get("sites", {}).values() if b["at"] == now]
    if any(q.distance(center) < 12 or q.distance(goal) < 8 for q in sites):
        return None
    avoid = [Point2(*p) for t, p in rec.get("visits", []) + rec.get("avoid", []) if 0 <= now - t < 70]
    options = []
    for q in sites + list(getattr(tactical, "resource_search_points", ())):
        confirmed = q in sites
        if not 12 <= center.distance(q) <= 55 or strength < 1.8 * danger(q) or exposure(q, zones) > 1:
            continue
        if not confirmed and (
            position_visible_now(world, q)
            or q.distance(home) < max(28, origin.distance(home) - 24)
            or any(q.distance(p) < 12 for p in avoid)
        ):
            continue
        options.append((not confirmed, center.distance(q) + danger(q) * 0.35, q))
    if not options:
        return None
    target = min(options, key=lambda x: x[:2])[2]
    points = path(tactical, center, target, zones)
    legs = [list(q) for q in points if center.distance(q) > 3.5]
    if not legs or any(exposure(q, zones) >= 3 for q in points):
        return None
    rec.pop("follow")
    rec["visits"] = [*rec.get("visits", [])[-12:], (now, list(origin)), (now, list(target))]
    rec["route"] = dict(
        start=now,
        progress=now,
        inspect=now + 1.6,
        best=1e6,
        legs=legs,
        goal=list(target),
        kind="continue",
        pull=False,
        hops=note["hops"] + 1,
    )
    info.update(
        route_event="continue",
        maneuver="continue",
        destination=list(target),
        leg=legs[0],
        redirected=True,
        objective_status="follow_visible" if target in sites else "follow_resource",
    )
    return Point2(*legs[0])


def advance(
    memory: dict[str, Any],
    world: GameState,
    tactical: Any,
    home: Point2,
    center: Point2,
    goal: Point2,
    front: list[UnitInstance],
    strength: float,
    danger: Callable[[Point2], float],
    info: dict[str, Any],
    *,
    enabled: bool,
    can_search: bool,
) -> Point2:
    now = world.game_time
    rec = memory.setdefault("maneuver", {})
    if not enabled or len(front) < 6 or not getattr(tactical, "reachable_search_cells", ()):
        rec.pop("follow", None)
        if rec.pop("route", None):
            info["route_event"] = "interrupted"
        if memory.get("phase") == "retreat" and rec.get("crossing"):
            rec["crossing"]["retreated"] = True
        rec.pop("quiet", None)
        return goal
    route = rec.get("route")
    if route:
        # Clear the local leg on arrival, after a timeout, or on newly observed danger.
        way = Point2(*route["legs"][0])
        gap = center.distance(way)
        if gap < route["best"] - 1:
            route.update(best=gap, progress=now)
        if gap <= 3.5:
            route["legs"].pop(0)
            route["passed"] = route.get("passed", 0) + 1
            route.update(best=1e6, progress=now)
        refresh(route, world, tactical, center, info)
        if (
            not route["legs"]
            or now - route["start"] > deadline(route)
            or stalled(route, now, center, bool(memory.get("operation")))
        ):
            rec.pop("route", None)
            if route["legs"]:
                info["route_event"] = "stuck"
                rec["retry"] = now + 3
            else:
                info["route_event"] = "arrived"
                if route["kind"] in {"switch", "continue"} and route.get("hops", 0) < 2:
                    rec["follow"] = dict(at=route["goal"], since=now, hops=route.get("hops", 0))
                rec.pop("crossing", None)
            return Point2(*route["goal"])
        way = Point2(*route["legs"][0])
        if now >= route["inspect"]:
            route["inspect"] = now + 1.6
            fresh = observed(world, center, way)
            if corridor(center, way, fresh) and exposure(way, fresh) > max(3.0, exposure(center, fresh) + 1):
                rec.pop("route", None)
                goal = Point2(*route["goal"])
                rec["retry"] = now
                info["route_event"] = "blocked"
                route = None
        if route:
            info.update(
                maneuver=route["kind"],
                destination=route["goal"],
                leg=route["legs"][0],
                turn=route["kind"] == "flank" and len(route["legs"]) > 1 and now - route["start"] < 24,
                pull=now - route["start"] < 2.5 and route["pull"],
            )
            return way
    if now < rec.get("check", 0):
        return goal
    rec["check"] = now + 0.54
    zones = observed(world, center, goal)
    alert = corridor(center, goal, zones) or formation_warning(center, goal, zones)
    prior = previous_lane(memory, world, center, goal) if not alert and len(front) >= 10 else None
    if not alert and not prior:
        if can_search and now - memory.get("_pursuit_damage_at", -100) > 4:
            if len(front) >= 12:
                next_leg = continue_lane(memory, world, tactical, home, center, goal, strength, danger, zones, info)
                if next_leg:
                    return next_leg
            new = sweep(rec, world, tactical, home, center, goal, front, strength, danger, info)
            if new is not None:
                rec.pop("follow", None)
                info.update(route_event="sweep", destination=list(new))
                return new
        else:
            rec.pop("quiet", None)
        return goal
    rec.pop("quiet", None)
    rec.pop("follow", None)
    if prior:
        info["previous_crossing"] = list(prior.center)
        zones.append(prior)
    else:
        info["hazard"] = alert
        rec["crossing"] = dict(at=now, point=alert["point"])
    if alert and alert["ahead"] <= 8 and unsafe_contact(front, strength, danger(center), alert["pressure"]):
        info.update(route_event="unsafe_contact", disengage=True)
        return goal
    if not prior and now < rec.get("retry", 0):
        return goal
    rec["retry"] = now + 5
    destination = goal
    change = bool(prior) or exposure(goal, zones) >= 3.5 or (now - rec.get("failed", -100) < 28)
    if alert and memory.get("operation") and danger(Point2(*alert["point"])) > 1.2 * strength:
        change = True
    if change and len(front) >= 10 and now - rec.get("switch", -100) >= 24:
        dest = alternative(memory, world, tactical, home, center, goal, danger, strength, zones)
        if dest:
            destination = dest
    planning = [Zone(z.center, z.reach + 2, z.heavy, z.name) for z in zones] if destination == goal and alert else zones
    waypoints = path(tactical, center, destination, planning)
    # Never issue a high-risk direct attack just because the solver returned a path.
    while waypoints and waypoints[0].distance(center) < 3.5:
        waypoints.pop(0)
    unsafe = not waypoints or any(
        exposure(p, zones) >= max(alert.get("pressure", 0) * 0.88, 3.0) for p in waypoints if p.distance(center) > 5
    )
    if unsafe or destination == goal and len(waypoints) == 1:
        rec["failed"] = now
        info["route_event"] = "no_lane"
        if alert and alert["ahead"] <= 8 and alert["pressure"] >= 5 and strength < 3 * danger(center):
            info["disengage"] = True
        return goal
    move = "switch" if destination != goal else "flank"
    if move == "switch":
        rec["switch"] = now
        rec["avoid"] = [*rec.get("avoid", [])[-4:], (now, list(goal))]
    route = dict(
        start=now,
        progress=now,
        inspect=now + 1.6,
        best=1e6,
        legs=[list(p) for p in waypoints],
        goal=list(destination),
        kind=move,
        danger=alert.get("point"),
        early=bool(prior),
        pull=bool(alert and alert["ahead"] <= 6),
    )
    rec["route"] = route
    info.update(
        route_event=move,
        maneuver=move,
        destination=route["goal"],
        leg=route["legs"][0],
        turn=move == "flank",
        pull=route["pull"],
        redirected=True,
        objective_status="maneuver_" + move,
    )
    return waypoints[0]
