"""Reconcile observed structures with an ongoing attack and retire stalled searches."""

from __future__ import annotations

from collections.abc import Callable
from math import ceil, isfinite
from typing import Any

from game import GameState, GridPos, Point2, UnitInstance

from .battle_objectives import position_visible_now
from .search_coverage import unseen_patches

BASES = {"command_center", "orbital_command", "planetary_fortress", "nexus", "hatchery", "lair", "hive"}


def observe_sites(memory: dict[str, Any], world: GameState) -> dict[str, dict[str, Any]]:
    """A sighting survives a scout's departure, never a visible contradiction."""
    now = world.game_time
    sites: dict[str, dict[str, Any]] = memory.setdefault("sites", {})
    seen = set()
    for b in world.buildings:
        p = b.placement.center
        if b.owner <= 0 or b.hp <= 0 or p is None or not all(isfinite(c) for c in p):
            continue
        key = b.building_ref
        seen.add(key)
        sites[key] = {"at": now, "point": list(p), "type": b.type_ref, "hp": b.hp}
    for key, row in list(sites.items()):
        if key not in seen and (not 0 <= now - row["at"] <= 60 or position_visible_now(world, Point2(*row["point"]))):
            del sites[key]
    return sites


def economic_search(
    world: GameState,
    tactical: Any,
    home: Point2,
    avoid: list[Point2],
    *,
    partner: Point2 | None = None,
    origin: Point2 | None = None,
    limit: float = 58.0,
    recent: tuple[Point2, ...] = (),
) -> Point2 | None:
    """Prioritize known resource landmarks, never infer that a base exists there."""
    visibility = world.map_layers.get("visibility")
    if visibility is None or not hasattr(tactical, "region_center"):
        return None
    try:
        start = tactical.region_center("enemy_base")
    except KeyError:
        return None
    if not isinstance(start, Point2) or not all(isfinite(x) for x in start):
        return None
    workers = [
        u.pos for u in world.units if u.owner > 0 and u.hp > 0 and u.type_ref.endswith(("/drone", "/probe", "/scv"))
    ]

    def side(p: Point2) -> float:
        return (p.x - home.x) * (start.y - home.y) - (p.y - home.y) * (start.x - home.x)

    def score(p: Point2) -> tuple[float, float, float]:
        # A sighting close to a resource cluster is stronger evidence than an
        # unvisited expansion. Favor the opposite flank from an existing patrol.
        value = p.distance(start) + 0.23 * p.distance(home)
        if visibility.get(GridPos(int(p.x), int(p.y))) == 0:
            value -= 16
        if any(p.distance(u) <= 14 for u in workers):
            value -= 36
        if any(p.distance(q) <= 16 for q in recent):
            value -= 23
        if partner is not None and side(partner) * side(p) < 0:
            value -= 24
        return value, p.x, p.y

    options = (
        p
        for p in getattr(tactical, "resource_search_points", ())
        if isinstance(p, Point2)
        and all(isfinite(x) for x in p)
        and 0 <= p.x < visibility.width
        and 0 <= p.y < visibility.height
        and p.distance(home) > 22
        and (origin is None or p.distance(origin) <= limit)
        and not position_visible_now(world, p)
        and all(p.distance(q) > 12 for q in avoid)
    )
    return min(options, key=score, default=None)


def next_search(
    world: GameState, tactical: Any, center: Point2, home: Point2, avoid: list[Point2], *, scout: bool
) -> Point2 | None:
    """Prefer previously unseen expansion sites, then connected gaps in actual vision."""
    if world.map_layers.get("visibility") is None:
        return None
    resources: tuple[Point2, ...] = getattr(tactical, "resource_search_points", ())

    def eligible(p: Point2) -> bool:
        return (
            isinstance(p, Point2)
            and all(isfinite(x) for x in p)
            and 0 <= p.x < world.map_layers["visibility"].width
            and 0 <= p.y < world.map_layers["visibility"].height
            and p.distance(home) > 22
            and not position_visible_now(world, p)
            and all(p.distance(other) > 12 for other in avoid)
        )

    def rank(p: Point2) -> tuple[bool, float]:
        # Reveal new expansions before revisiting previously explored sites.
        known = world.map_layers["visibility"].get(GridPos(int(p.x), int(p.y))) != 0
        return known, center.distance(p) + (0.25 * home.distance(p) if not scout else 0)

    sites = [p for p in resources if eligible(p)]
    if sites:
        return min(sites, key=rank)
    local, other, _ = unseen_patches(world, tactical, center, [{"point": list(p)} for p in avoid])
    for point in (local, other):
        if point is not None and eligible(point):
            return point
    return min((p for p in getattr(tactical, "search_points", ()) if eligible(p)), key=rank, default=None)


def _workers_only(world: GameState, start: Point2, end: Point2) -> bool:
    """Require actual worker contact and no observed ground defenders along the short move."""
    dx, dy = end.x - start.x, end.y - start.y

    def nearby(p: Point2) -> bool:
        t = max(0.0, min(1.0, ((p.x - start.x) * dx + (p.y - start.y) * dy) / max(1.0, dx * dx + dy * dy)))
        return p.distance(Point2(start.x + t * dx, start.y + t * dy)) <= 19

    workers = False
    for u in world.units:
        if u.owner <= 0 or u.hp <= 0 or not nearby(u.pos):
            continue
        if u.type_ref.endswith(("/drone", "/probe", "/scv")):
            workers = True
        elif u.combat is None or u.combat.ground_dps > 0:
            return False
    return workers and not any(
        b.owner > 0
        and b.hp > 0
        and b.placement.center is not None
        and nearby(b.placement.center)
        and (b.combat is None or b.combat.ground_dps > 0)
        for b in world.buildings
    )


def direct_attack(
    memory: dict[str, Any],
    world: GameState,
    tactical: Any,
    front: list[UnitInstance],
    center: Point2,
    home: Point2,
    goal: Point2,
    info: dict[str, Any],
    danger: Callable[[Point2], float],
    strength: float,
    allow: bool,
    *,
    contact_power: float = 0.0,
) -> Point2:
    """Only override orders in a healthy, uncontested push. Defense and retreat win."""
    now = world.game_time
    sites = observe_sites(memory, world)
    record = memory.setdefault("director", {})
    info["known_sites"] = len(sites)
    info["visible_sites"] = sum(site["at"] == now for site in sites.values())
    if (
        not allow
        or len(front) < 6
        or now - memory.get("_pursuit_damage_at", -1000) < 5
        or strength <= 0
        or sum(u.hp_ratio for u in front) / len(front) < 0.6
    ):
        record.pop("watch", None)
        return goal
    avoid = [row for row in record.get("deferred", []) if 0 <= now - row["at"] < 65]
    record["deferred"] = avoid
    occupied = any(row["at"] == now and Point2(*row["point"]).distance(goal) <= 12 for row in sites.values())
    # Median distance avoids interpreting one stranded unit as a stalled army.
    distances = sorted(u.pos.distance(goal) for u in front)
    gap = distances[len(front) // 2]
    # Workers at a depleted site can otherwise hold the entire army in
    # place. Under contact only permit a short, verified move to a visible
    # building. Never start a blind search or rely on a remembered address.
    guarded = contact_power != 0
    if guarded and (
        not isfinite(contact_power)
        or contact_power <= 0
        or strength < 4 * contact_power
        or occupied
        or gap > 12
        or len(front) < 20
        or sum(u.pos.distance(goal) <= 16 for u in front) < ceil(len(front) * 0.6)
    ):
        record.pop("watch", None)
        return goal
    health = sum(row["hp"] for row in sites.values() if row["at"] == now and Point2(*row["point"]).distance(goal) <= 12)
    watch = record.get("watch")
    if (
        not watch
        or Point2(*watch["point"]).distance(goal) > 4
        or now < watch["since"]
        or gap < watch["best"] - 2
        or (health and health < watch["hp"])
        or bool(health) != bool(watch["hp"])
    ):
        watch = {"point": list(goal), "since": now, "best": gap, "hp": health}
        record["watch"] = watch
    elapsed = now - watch["since"]
    info["no_progress_s"] = int(elapsed)
    # After a successful crossing, a concentrated late wave should not wait
    # thirty seconds at an unoccupied landmark for incomplete vision to change.
    sweeping = bool(
        now >= 360
        and not guarded
        and not occupied
        and gap <= 12
        and len(front) >= 20
        and world.map_layers.get("visibility") is not None
        and position_visible_now(world, goal)
        and not sites
        and info.get("objective_status") != "observing_noncombat"
    )
    stalled = (
        elapsed >= (9 if sweeping else 30)
        and (gap > 12 or not occupied)
        and sum(u.pos.distance(center) <= 18 for u in front) >= ceil(len(front) * 0.6)
    )
    if not stalled and (
        occupied or info.get("objective_status") == "observing_noncombat" or now - record.get("switch", -1000) < 7
    ):
        return goal
    candidates = []
    for row in sites.values():
        p = Point2(*row["point"])
        if p.distance(goal) <= 12 or any(p.distance(Point2(*v["point"])) <= 10 for v in avoid):
            continue
        if guarded and (
            row["at"] != now
            or center.distance(p) > 46
            or not position_visible_now(world, p)
            or not _workers_only(world, center, p)
        ):
            continue
        risk = danger(p)
        if not isfinite(risk) or strength < risk * (4 if guarded else 1.3):
            continue
        age = now - row["at"]
        bonus = 28 if row["type"].split("/")[-1] in BASES else 0
        # Current sightings outrank remembered ones, even during a long search.
        candidates.append(((age > 0, center.distance(p) + risk * 0.35 + age - bonus, p.x, p.y), p))
    chosen = min(candidates, key=lambda entry: entry[0])[1] if candidates else None
    reason = "retarget_observed"
    if chosen is None and not guarded and stalled and not occupied and len(front) >= 10:
        excluded = [goal, *[Point2(*v["point"]) for v in avoid]]
        if sweeping:
            chosen = economic_search(world, tactical, home, excluded)
        if chosen is None:
            chosen = next_search(world, tactical, center, home, excluded, scout=False)
        if chosen is not None and strength >= danger(chosen) * 1.3:
            reason = "search_stalled_unknown"
            if sweeping:
                memory["quick_searches"] = memory.get("quick_searches", 0) + 1
        else:
            chosen = None
    if chosen is None:
        return goal
    if stalled:
        record["deferred"] = [*avoid, {"at": now, "point": list(goal)}][-8:]
    record.update(watch=None, switch=now)
    info.update(
        objective_status=reason,
        objective_visible_empty=False,
        evaluated_objective=list(goal),
        redirected=True,
        worker_bypass=guarded,
        site_current=any(row["at"] == now and row["point"] == list(chosen) for row in sites.values()),
    )
    return chosen
