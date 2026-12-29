"""Allocate a home guard and stage incoming units behind a screened tank line."""

from dataclasses import replace
from math import hypot
from typing import Any

from game import GameState, Point2, UnitInstance
from game.events import Intent

from .engagement import INFANTRY, dangerous
from .perimeter import fallback, protect, relief
from .threats import SIEGED, TANK, visible

HALLS = {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}


def layout(tactical: Any, world: GameState, base: Point2, approach: Point2, depth: int) -> dict[str, Any]:
    """Snap staggered fallback positions to observed, ground-connected tiles."""
    dx, dy = approach.x - base.x, approach.y - base.y
    length = hypot(dx, dy)
    if length < 1:
        return {}
    dx, dy = dx / length, dy / length
    occupied = [
        b.placement.center
        for b in world.buildings
        if b.hp > 0 and b.placement.center and b.placement.center.distance(base) < 23
    ]
    cells: list[Point2] = [
        q
        for q in tactical.reachable_search_cells
        if 4 <= q.distance(base) <= 20 and all(q.distance(b) >= 2.2 for b in occupied)
    ]
    if not cells:
        return {}

    def choose(a: float, b: float) -> Point2:
        p = Point2(base.x + a * dx - b * dy, base.y + a * dy + b * dx)
        return min(cells, key=p.distance)

    line = [choose(depth, -2.8), choose(depth - 2, 2.8), choose(depth - 4, -5), choose(depth - 4, 5)]
    screen = [choose(depth + 4, j) for j in (-4, 0, 4)]
    if min((q.x - base.x) * dx + (q.y - base.y) * dy for q in screen) < depth - 1:
        return {}
    return dict(
        tanks=[list(q) for q in line], screen=[list(q) for q in screen], rally=list(choose(max(4, depth - 4), 0))
    )


def garrison(old: list[str], front: list[UnitInstance], base: Point2, *, launch: bool, finish: bool) -> list[str]:
    if finish or len(front) < 16:
        return []
    quota = min(8, len(front) // 5) if len(front) >= 20 else min(3, len(old))
    existing = set(old)
    # Never send frontline troops back across the map to replace a missing guard.
    units = [u for u in front if u.unit_ref in existing or launch and u.pos.distance(base) < 29]
    units.sort(
        key=lambda u: (u.unit_ref not in existing, u.pos.distance(base), u.type_ref != "terran/marine", u.unit_ref)
    )
    return [u.unit_ref for u in units[:quota]]


def prepare(p: Any, w: GameState, s: Any, prior: list[Intent]) -> None:
    """Reconcile membership every tick. Only the existing group and free support are eligible."""
    now = w.game_time
    a = s.variables.get("_arsenal", {})
    battle = s.variables.get("_battle", {})
    d = battle.get("decision", {})
    tactical = getattr(p, "_tactical", None)
    line = s.variables.setdefault("_line", {})
    line.pop("active", None)
    battle["reserve_refs"] = []
    if (
        not a
        or (d.get("command") or {}).get("mode") == "withdraw"
        or not p.config.macro_enabled
        or a.get("revision") != p.control.revision
        or not 0 <= now - a.get("now", -10) < 1
        or d.get("time") != now
        or tactical is None
        or not getattr(tactical, "reachable_search_cells", ())
    ):
        line.clear()
        return
    gid = next((slot.get("bound_group_id") for slot in s.ir.group_slots if slot["name"] == "main"), None)
    if gid not in p.groups.groups or p.groups.get(gid).status != "active":
        line.clear()
        return
    if line.get("revision") != p.control.revision:
        line.clear()
        line["revision"] = p.control.revision
    roster = {u.unit_ref for u in p.pool.group_units(gid)}
    excluded = set(p.pool.user_leased) | set(s.variables.get("_field", {}).get("diverted", ()))
    excluded.update(r for i in prior if i.reason != "flow" for r in i.unit_refs)
    own = [u for u in w.units if u.owner == 0 and u.hp > 0 and u.unit_ref not in excluded]
    front = [u for u in own if u.unit_ref in roster and u.type_ref in INFANTRY]
    tanks = [u for u in own if u.unit_ref in p.pool.free and u.type_ref in SIEGED | {TANK}]
    bases = [
        b.placement.center
        for b in w.buildings
        if b.owner == 0
        and b.type_ref in HALLS
        and b.hp > 0
        and b.placement.center
        and (b.progress is None or b.progress >= 0.8)
    ]
    if not bases:
        line.clear()
        return
    try:
        enemy = tactical.region_center("enemy_base")
    except KeyError:
        line.clear()
        return
    if not isinstance(enemy, Point2):
        line.clear()
        return
    hostiles = [u for u in w.units if u.owner > 0 and u.hp > 0 and dangerous(u) and visible(w, u.pos)]
    defend = battle.get("goal_kind") == "defend"
    goal = Point2(*d["target"]) if defend and d.get("target") else None
    base = min(bases, key=lambda b: b.distance(goal or enemy))
    foes = [u for u in hostiles if base.distance(u.pos) < 33]
    nearest = min(foes, key=lambda u: base.distance(u.pos), default=None)
    gap = base.distance(nearest.pos) if nearest else 99
    active = bool(defend and (foes or d.get("early_defense")))
    if active:
        if not line.get("under_alarm") and now - line.get("alarm", -100) > 6:
            line["since"] = now
        line["alarm"] = now
    line["under_alarm"] = active
    since = now - line.get("since", now)
    if gap < 8:
        phase = "breach"
    elif active:
        phase = (
            "assemble"
            if since < 7 and sum(u.pos.distance(base) < 19 for u in front) < max(8, len(front) * 0.55)
            else "defend"
        )
    elif now - line.get("alarm", -100) < 6:
        phase = "cover"
    else:
        phase = "watch"
    # Retreat to the inner position before a collapsing forward screen is overrun.
    local = sum(u.pos.distance(base) < 19 for u in front)
    inner = gap < 15 or active and len(foes) > max(5, local * 1.3)
    depth = 6 if inner else 10
    direction = nearest.pos if nearest and gap >= 4 else enemy
    if (
        line.get("base") != list(base)
        or line.get("depth") != depth
        or now >= line.get("refresh", 0)
        or active
        and not line.get("contact")
    ):
        line.update(
            base=list(base),
            depth=depth,
            refresh=now + (3 if active else 10),
            contact=active,
            layout=layout(tactical, w, base, direction, depth),
        )
    points = line["layout"]
    helpers = [
        u
        for u in own
        if u.type_ref in INFANTRY
        and u.unit_ref in p.pool.free
        and u.unit_ref not in roster
        and (not u.orders or u.unit_ref in line.get("jobs", {}))
        and u.pos.distance(base) < 18
    ]
    fall = fallback(line, tactical, w, base, bases, hostiles, front + helpers, tanks, defend)
    if fall:
        phase = "fallback"
        points = fall
    if not points:
        line.clear()
        return
    pushing = s.active_step_id == "attack" and not defend
    finish = bool(
        d.get("endgame")
        or d.get("objective_status") in {"sweep_visible", "sweep_recheck", "search_exhausted"}
        or battle.get("maneuver", {}).get("swept", -100) + 35 > now
    )
    guards = (
        garrison(
            line.get("guards", []),
            front,
            base,
            launch=pushing and now - battle.get("attack_since", -100) < 5,
            finish=finish,
        )
        if pushing
        else []
    )
    battle["reserve_refs"] = guards
    holders: dict[str, list[float]] = {}
    old = list(line.get("holders", {}))
    if not finish or active or fall:
        n = min(4, len(tanks)) if active or phase == "cover" else min(2, len(tanks) // 2)
        for u in sorted(
            tanks, key=lambda u: (old.index(u.unit_ref) if u.unit_ref in old else 50, u.pos.distance(base), u.unit_ref)
        )[:n]:
            holders[u.unit_ref] = points["tanks"][len(holders)]
    line.update(active=now, guards=guards, holders=holders, phase=phase, station=points.get("hall", list(base)))
    # Minor incursions still get immediate interception.
    jobs: dict[str, tuple[str, list[float]]] = {}
    rally = Point2(*points["rally"])
    for j, u in enumerate(sorted(front, key=lambda u: u.unit_ref)):
        ref = u.unit_ref
        if ref in guards and phase == "watch":
            jobs[ref] = ("reserve", points["screen"][j % 3])
        elif phase in ("defend", "assemble", "cover"):
            far = u.pos.distance(rally) > 14 and u.pos.distance(base) > 20
            if phase == "assemble" and (far or u.hp_ratio < 0.5 or local < 6):
                jobs[ref] = ("rally", points["rally"])
            elif phase != "cover" or u.pos.distance(base) < 25:
                jobs[ref] = ("screen", points["screen"][j % 3])
    eligible = front + helpers
    if fall:
        for j, u in enumerate(eligible):
            if u.pos.distance(rally) > 5:
                jobs[u.unit_ref] = ("fallback", points["rally"])
            else:
                jobs[u.unit_ref] = ("regroup", points["screen"][j % 3])
        relief(tactical, w, fall, eligible, hostiles, jobs)
        line["pairs"] = {}
    else:
        if active and phase != "breach":
            for u in helpers:
                jobs[u.unit_ref] = ("screen", points["screen"][len(jobs) % 3])
        protect(line, tactical, w, eligible, tanks, foes, direction, jobs)
    # Release unneeded guards even when Flow considers the last army order a duplicate.
    occupied = {r for i in prior for r in i.unit_refs}
    if pushing and d.get("target") and d.get("reason") != "local_force_disadvantage":
        for u in front:
            if u.unit_ref not in jobs and u.unit_ref in line.get("jobs", {}) and u.unit_ref not in occupied:
                jobs[u.unit_ref] = ("release", d["target"])
    line["jobs"] = {r: k for r, k in jobs.items() if k[0] != "release"}
    line["issue"] = jobs
    d["defense_line"] = dict(
        phase=phase,
        base=list(base),
        depth=depth,
        rally=points["rally"],
        guards=len(guards),
        home=sum(u.unit_ref in guards and u.pos.distance(base) < 20 for u in front),
        assigned=len(holders),
        assembled=local,
        sieged=sum(u.unit_ref in holders and u.type_ref in SIEGED and u.pos.distance(base) < 18 for u in tanks),
        screen=sum(
            u.pos.distance(base) < 20
            and any(u.pos.distance(t.pos) < 8 for t in tanks if t.type_ref in SIEGED and t.unit_ref in holders)
            for u in front
        ),
        foes=len(foes),
        incoming=sum(k == "relief" for k, _ in jobs.values()),
        paired=len(line["pairs"]),
        protected=sum(
            t.type_ref in SIEGED
            and t.unit_ref in holders
            and t.pos.distance(base) < 18
            and any(u.pos.distance(t.pos) < 8 for u in eligible)
            for t in tanks
        ),
        station=line["station"],
        at_rally=sum(u.pos.distance(rally) <= 7 for u in eligible),
        yielded=bool(fall and fall["hall"] != list(base)),
    )


def orders(s: Any, w: GameState, intents: list[Intent]) -> list[Intent]:
    line = s.variables.get("_line", {})
    now = w.game_time
    if line.get("active") != now:
        return intents
    jobs = line["issue"]
    last = line.get("orders", {})
    # A shot at a retreating target must not drag an escort away from the gun.
    locked = s.variables.get("_micro", {}).get("escapes", {})
    jobs = {r: job for r, job in jobs.items() if locked.get(r, 0) <= now}
    must_move = {
        u.unit_ref
        for u in w.units
        if u.unit_ref in jobs
        and (
            jobs[u.unit_ref][0] == "fallback"
            or jobs[u.unit_ref][0] == "guard"
            and u.pos.distance(Point2(*jobs[u.unit_ref][1])) > 6
        )
    }

    def displaced(i: Intent, r: str) -> bool:
        return r in jobs and (
            i.reason in {"flow", "contact_attack"}
            or r in must_move
            and i.reason in {"contact_focus_fire", "contact_screen", "contact_move", "contact_stage", "contact_spread"}
        )

    other = {r for i in intents for r in i.unit_refs if not displaced(i, r)}
    line["orders"] = {}
    output = []
    for i in intents:
        keep = tuple(r for r in i.unit_refs if not displaced(i, r))
        if keep or not i.unit_refs:
            output.append(i if keep == i.unit_refs else replace(i, unit_refs=keep))
    # Keep combat shots and emergency dodge orders. Reissue only after a change or a bounded interval.
    for u in w.units:
        r = u.unit_ref
        if r not in jobs or r in other:
            continue
        kind, point = jobs[r]
        prev = last.get(r)
        if kind in {"regroup", "guard", "relief", "fallback"} and u.orders:
            order = u.orders[0]
            pos = order.get("target_point")
            verb = "MOVE" if kind == "fallback" else "ATTACK"
            if (
                pos
                and verb in str(order.get("ability", "")).upper()
                and hypot(pos["x"] - point[0], pos["y"] - point[1]) < 0.4
            ):
                line["orders"][r] = (kind, point, now)
                continue
        if prev and prev[0] == kind and prev[1] == point and 0 <= now - prev[2] < (2.5 if kind == "reserve" else 1.35):
            line["orders"][r] = prev
            continue
        target = Point2(*point)
        if kind == "reserve" and u.pos.distance(target) < 2 and not u.orders:
            continue
        line["orders"][r] = (kind, point, now)
        output.append(
            Intent(
                kind="move" if kind == "fallback" else "attack",
                unit_refs=(r,),
                type_ref=u.type_ref,
                target=target,
                reason="contact_" + kind,
            )
        )
    return output
