"""Local finishing orders for a concentrated infantry wave with a safe reserve.

Only visible structures may be targeted by tag. Evidence in fog can at most
justify a bounded attack-move to check an area. No kill is inferred here.
"""

from __future__ import annotations

from collections import defaultdict
from math import ceil
from typing import Any

from game import GameState, Point2, UnitInstance
from game.events import Intent

from .battle_objectives import position_visible_now
from .objective_director import BASES, economic_search

INFANTRY = {"terran/marine", "terran/marauder"}


def _targets(world: GameState, goal: Point2) -> dict[str, Any]:
    return {
        b.building_ref: b
        for b in world.buildings
        if b.owner > 0
        and b.hp > 0
        and b.placement.center is not None
        and b.placement.center.distance(goal) <= 26
        and position_visible_now(world, b.placement.center)
    }


def _threats(world: GameState) -> list[Point2]:
    hostile = [
        u.pos
        for u in world.units
        if u.owner > 0
        and u.hp > 0
        and (u.combat is None or u.combat.ground_dps > 0)
        and not u.type_ref.endswith(("/scv", "/probe", "/drone"))
    ]
    hostile.extend(
        b.placement.center
        for b in world.buildings
        if b.owner > 0 and b.hp > 0 and b.placement.center is not None and (b.combat is None or b.combat.ground_dps > 0)
    )
    return hostile


def _group_orders(members: list[UnitInstance], kind: str, target: Point2 | str, reason: str) -> list[Intent]:
    by_type: dict[str, list[str]] = defaultdict(list)
    for u in members:
        by_type[u.type_ref].append(u.unit_ref)
    return [
        Intent(
            kind=kind,
            type_ref=t,
            unit_refs=tuple(refs),
            target=target,
            params={"require_enemy": True} if kind == "focus_fire" else {},
            reason=reason,
        )
        for t, refs in sorted(by_type.items())
    ]


def _probe(
    world: GameState,
    tactical: Any,
    home: Point2,
    goal: Point2,
    field: dict[str, Any],
    battle: dict[str, Any],
    threats: list[Point2],
) -> Point2 | None:
    # Do not send a second squad down a route that is already being checked.
    avoid = [
        goal,
        *threats,
        *[Point2(*v["point"]) for v in field.get("visits", ())],
        *[Point2(*job["goal"]) for job in field.get("scouts", {}).values()],
    ]
    # The engine can report a building when the edge of its footprint is
    # visible but its centre is not. Probe by location only, never fire by tag.
    if world.game_time >= 360 and position_visible_now(world, goal):
        edges = [
            b.placement.center
            for b in world.buildings
            if b.owner > 0
            and b.hp > 0
            and b.placement.center is not None
            and 12 < b.placement.center.distance(goal) <= 26
            and b.placement.center.distance(home) > 22
            and not position_visible_now(world, b.placement.center)
            and all(b.placement.center.distance(x) > 12 for x in avoid)
        ]
        if edges:
            return min(edges, key=goal.distance)
    old = []
    for site in battle.get("sites", {}).values():
        p = Point2(*site["point"])
        if (
            0 < world.game_time - site["at"] <= 60
            and p.distance(goal) <= 46
            and p.distance(home) > 22
            and not position_visible_now(world, p)
            and all(p.distance(x) > 12 for x in avoid)
        ):
            old.append(p)
    if old:
        return min(old, key=goal.distance)
    return economic_search(world, tactical, home, avoid, origin=goal, limit=58 if world.game_time >= 360 else 46)


def finishing_orders(
    battle: dict[str, Any],
    field: dict[str, Any],
    world: GameState,
    tactical: Any,
    home: Point2,
    front: list[UnitInstance],
    push: bool,
) -> list[Intent]:
    d = battle.get("decision", {})
    now = world.game_time
    jobs = field.pop("finishing", {})
    d.pop("endgame", None)
    blocked = field["blocked_sites"] = {
        ref: until for ref, until in field.get("blocked_sites", {}).items() if 0 < until - now <= 12
    }
    diverted = field["diverted"]
    own = {u.unit_ref: u for u in front if u.type_ref in INFANTRY and u.unit_ref not in diverted}
    if (
        not push
        or d.get("maneuver")
        or not d.get("can_finish", True)
        or not d.get("target")
        or d.get("focus_ref")
        or d.get("early_defense")
    ):
        return []
    goal = Point2(*d["target"])
    point = [goal.x, goal.y]
    near = [u for u in own.values() if u.pos.distance(goal) <= 16]
    threats = _threats(world)
    sites = _targets(world, goal)
    safe = (
        world.map_layers.get("visibility") is not None
        and len(own) >= 16
        and len(near) >= max(12, ceil(len(own) * 0.6))
        and d.get("own_power", 0) >= max(1, 2 * d.get("local_enemy_power", 0))
        and now - battle.get("_pursuit_damage_at", -1000) >= 3
        and not any(p.distance(goal) < 18 for p in threats)
    )
    # Release old orders immediately on contact or lost vision, never redirect a leased unit.
    keep: dict[str, Any] = {}
    release = []
    for ref, job in jobs.items():
        if ref not in own:
            continue
        u = own[ref]
        target = job["target"]
        valid = (
            safe
            and job["anchor"] == point
            and now - job["start"] >= 0
            and u.hp_ratio >= 0.65
            and all(p.distance(u.pos) > 13 for p in threats)
        )
        if isinstance(target, str):
            b = sites.get(target)
            valid = valid and b is not None and b.placement.center.distance(Point2(*job["position"])) <= 3
            if valid and b is not None:
                valid = all(p.distance(b.placement.center) > 13 for p in threats)
                health = b.hp + (b.combat.shields if b.combat else 0)
                if health < job["hp"]:
                    job.update(hp=health, progress=now)
                if now - job["progress"] >= 7:
                    blocked[target] = now + 12
                    valid = False
        else:
            loc = Point2(*target)
            valid = valid and not sites and u.pos.distance(loc) > 6 and all(p.distance(loc) > 13 for p in threats)
        if valid and now - job["start"] < job["limit"]:
            keep[ref] = job
        else:
            release.append(u)
    actions = []
    if release:
        actions.extend(_group_orders(release, "attack", goal, "field_resume"))
        diverted.extend(u.unit_ref for u in release)
    if not safe:
        return actions
    actions.extend(_assign(world, tactical, home, goal, field, battle, sites, near, keep, threats))
    field["finishing"] = keep
    diverted.extend(keep)
    aimed = {j["target"] for j in keep.values() if isinstance(j["target"], str)}
    checking = sum(not isinstance(j["target"], str) for j in keep.values())
    d["endgame"] = {
        "at_goal": len(near),
        "buildings": len(sites),
        "groups": len(aimed),
        "focusing": len(keep) - checking,
        "checking": checking,
    }
    return actions


def _assign(
    world: GameState,
    tactical: Any,
    home: Point2,
    goal: Point2,
    field: dict[str, Any],
    battle: dict[str, Any],
    sites: dict[str, Any],
    near: list[UnitInstance],
    keep: dict[str, Any],
    threats: list[Point2],
) -> list[Intent]:
    now = world.game_time
    if now < field.get("finish_after", 0):
        return []
    field["finish_after"] = now + 2
    spare = [
        u
        for u in near
        if u.unit_ref not in keep
        and u.unit_ref not in field["diverted"]
        and u.hp_ratio >= 0.7
        and u.progress >= 1
        and all(p.distance(u.pos) > 13 for p in threats)
    ]
    budget = min(len(spare), int(len(near) * 0.65) - len(keep))
    if budget < 2:
        return []
    actions = []
    if not sites and not keep and len(near) >= 20 and now >= field.get("sweep_after", 0):
        split = now >= 360 and len(near) >= 28
        field["sweep_after"] = now + 10
        # Two small parties can check different resource clusters without
        # weakening the main body. _probe excludes the other party's visit.
        for _ in range(2 if split else 1):
            loc = _probe(world, tactical, home, goal, field, battle, threats)
            if loc is None or not 12 < loc.distance(goal) <= (58 if split else 46):
                break
            destination = loc
            wing = sorted([u for u in spare if u.unit_ref not in keep], key=lambda u: u.pos.distance(destination))[
                : min(budget, 4)
            ]
            if len(wing) < (3 if split else 2):
                break
            for u in wing:
                keep[u.unit_ref] = dict(target=list(loc), anchor=list(goal), start=now, limit=21 if split else 19)
            budget -= len(wing)
            field["visits"].append({"point": list(loc), "at": now})
            edge = any(b.owner > 0 and b.hp > 0 and b.placement.center == loc for b in world.buildings)
            actions.extend(_group_orders(wing, "attack", loc, "field_edge_probe" if edge else "field_sweep"))
        if actions:
            field["sweep_after"] = now + (18 if split else 23)
            if len({tuple(job["target"]) for job in keep.values()}) > 1:
                field["split_searches"] = field.get("split_searches", 0) + 1
        return actions
    active = {j["target"] for j in keep.values() if isinstance(j["target"], str)}

    def rank(b: Any) -> tuple[bool, float, str]:
        return b.type_ref.split("/")[-1] not in BASES, b.placement.center.distance(goal) + b.hp / 150, b.building_ref

    for b in sorted(sites.values(), key=rank):
        if budget < 2 or len(active) >= 3:
            break
        ref = b.building_ref
        pos = b.placement.center
        if ref in active or ref in field["blocked_sites"] or any(p.distance(pos) < 14 for p in threats):
            continue
        available = [
            u
            for u in spare
            if u.pos.distance(pos) <= 23
            and u.combat is not None
            and (u.combat.air_dps > 0 if b.combat and b.combat.flying else u.combat.ground_dps > 0)
        ]
        limit = 12 if b.type_ref.split("/")[-1] in BASES else 8
        n = min(budget, limit, max(3, ceil(b.hp / 85)))
        squad = sorted(available, key=lambda u: (u.pos.distance(pos), u.unit_ref))[:n]
        if len(squad) < 2:
            continue
        for u in squad:
            keep[u.unit_ref] = dict(
                target=ref,
                position=list(pos),
                anchor=list(goal),
                start=now,
                limit=13,
                hp=b.hp + (b.combat.shields if b.combat else 0),
                progress=now,
            )
            spare.remove(u)
        active.add(ref)
        actions.extend(_group_orders(squad, "focus_fire", ref, "field_finish"))
        budget -= len(squad)
    return actions
