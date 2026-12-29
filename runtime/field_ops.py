"""Small map probes and recovery of isolated infantry during an adaptive wave.

All bookkeeping belongs to its strategy. Never promote a scout to a lease:
manual control or a new group always takes precedence on the next snapshot.
"""

from __future__ import annotations

from typing import Any

from game import GameState, Point2, UnitInstance
from game.events import Intent

from .battle_strength import main_body
from .cleanup import finishing_orders
from .command_posture import current, note, support_minimum
from .event_source import EventSnapshot
from .executor import FlowRuntimeExecutor
from .objective_director import economic_search, next_search
from .reinforcements import columns, ready_batch

MARINE = "terran/marine"


def order(unit: UnitInstance, kind: str, target: Point2 | None, reason: str) -> Intent:
    return Intent(
        kind=kind, type_ref=unit.type_ref, unit_refs=(unit.unit_ref,), target=target, reason="field_" + reason
    )


def _risk(unit: UnitInstance, world: GameState, events: EventSnapshot | None) -> bool:
    if unit.hp_ratio < 0.65 or (events and "took_damage" in events.unit_events.get(unit.unit_ref, ())):
        return True
    for enemy in world.units:
        if (
            enemy.owner > 0
            and unit.pos.distance(enemy.pos) < 13
            and (enemy.combat is None or enemy.combat.ground_dps > 0)
        ):
            return True
    return any(
        b.owner > 0
        and b.placement.center is not None
        and b.placement.center.distance(unit.pos) < 13
        and (b.combat is None or b.combat.ground_dps > 0)
        for b in world.buildings
    )


def _rally_tile(field: dict[str, Any], world: GameState, tactical: Any, home: Point2) -> Point2:
    """Prefer an open approach within the existing home arrival radius."""
    if field.get("return_home") != list(home):
        cells = getattr(tactical, "reachable_search_cells", ())
        if not cells:
            return home
        field["return_home"] = list(home)
        field["return_tiles"] = [list(p) for p in cells if isinstance(p, Point2) and 5 <= p.distance(home) <= 8]
    nearby = [
        b.placement.center
        for b in world.buildings
        if b.placement.center is not None and b.placement.center.distance(home) <= 14
    ]
    blockers = [u.pos for u in world.units if u.owner == -1 and u.pos.distance(home) <= 12]
    candidates = (Point2(*row) for row in field["return_tiles"])
    return min(
        (p for p in candidates if all(p.distance(b) > 4 for b in nearby) and all(p.distance(r) > 2 for r in blockers)),
        key=lambda p: (abs(p.distance(home) - 7), p.x, p.y),
        default=home,
    )


def _scouts(
    field: dict[str, Any],
    world: GameState,
    home: Point2,
    tactical: Any,
    events: EventSnapshot | None,
    free: dict[str, UnitInstance],
    claimed: set[str],
    protected: set[str],
    front: list[UnitInstance],
    d: dict[str, Any],
    active: bool,
    can_send: bool,
    posture: dict[str, Any] | None = None,
) -> list[Intent]:
    now = world.game_time
    scouts = field.setdefault("scouts", {})
    visits = field["visits"] = [v for v in field.get("visits", []) if 0 <= now - v["at"] < 90][-16:]
    actions = []
    for ref, job in list(scouts.items()):
        unit = free.get(ref)
        if unit is None:
            if not job["returning"]:
                field["unavailable"] = field.get("unavailable", 0) + 1
                visits.append({"at": now, "point": job["goal"]})
            del scouts[ref]
            continue
        if not active:
            actions.append(order(unit, "stop", None, "stop"))
            del scouts[ref]
            continue
        target = Point2(*job["goal"])
        gap = unit.pos.distance(target)
        if gap < job["best"] - 1.5:
            job.update(best=gap, progress=now)
        if not job["returning"]:
            arrived = gap <= 6
            failed = now - job["progress"] >= 12 or now - job["start"] >= 70
            danger = _risk(unit, world, events)
            if not job.get("sighted") and any(
                b.owner > 0
                and b.hp > 0
                and b.placement.center is not None
                and b.placement.center.distance(unit.pos) <= 10
                for b in world.buildings
            ):
                # Nearby is evidence of proximity only, not attribution of first sight.
                job["sighted"] = True
                field["near_buildings"] = field.get("near_buildings", 0) + 1
            if arrived or failed or danger or not can_send:
                if not arrived:
                    cause = "threat" if danger else "timeout" if failed else "phase_change"
                    field[cause] = field.get(cause, 0) + 1
                if danger:
                    field["probe_after"] = max(field.get("probe_after", 0), now + 12)
                visits.append({"at": now, "point": list(target)})
                key = "inspected" if arrived else "recalled"
                field[key] = field.get(key, 0) + 1
                job.update(returning=True, sent=None, return_at=now)
        if job["returning"]:
            if unit.pos.distance(home) <= 10 or now - job["return_at"] >= 60:
                if job["sent"] is None:
                    actions.append(order(unit, "stop", None, "stop"))
                del scouts[ref]
                continue
            target = Point2(*field.get("return_point", home))
        if job["sent"] is None or now - job["sent"] >= 8:
            returning = job["returning"]
            actions.append(order(unit, "move" if returning else "attack", target, "recall" if returning else "scout"))
            job["sent"] = now
    if not can_send or now < field.get("probe_after", 0) or len(scouts) >= 2:
        return actions
    # A viable reinforcement cohort has priority, including mixed infantry.
    available = [
        u for ref, u in free.items() if ref not in claimed and u.type_ref == MARINE and u.progress >= 1 and not u.orders
    ]
    minimum = 2 if len(front) >= 12 else 3
    expedite = bool(
        posture
        and posture["choice"] == "SCOUT"
        and not scouts
        and len(front) >= 10
        and not d.get("local_enemy_power")
        and not d.get("visible_sites")
    )
    if len(available) < (1 if expedite else minimum) or (scouts and len(front) < 12):
        return actions
    field["probe_after"] = now + 6
    candidates = [
        u for u in available if u.unit_ref not in protected and u.hp_ratio >= 0.8 and not _risk(u, world, events)
    ]
    if not candidates:
        return actions
    avoid = [
        Point2(*d["target"]),
        *[Point2(*v["point"]) for v in visits],
        *[Point2(*job["goal"]) for job in scouts.values()],
    ]
    # Route around currently visible threats as well as sites already being checked.
    avoid.extend(e.pos for e in world.units if e.owner > 0 and (e.combat is None or e.combat.ground_dps > 0))
    avoid.extend(
        b.placement.center
        for b in world.buildings
        if b.owner > 0 and b.placement.center is not None and (b.combat is None or b.combat.ground_dps > 0)
    )
    partner = next((Point2(*job["goal"]) for job in scouts.values() if not job["returning"]), None)
    destination = economic_search(
        world, tactical, home, avoid, partner=partner, recent=tuple(Point2(*p) for p in field.get("recent_economy", ()))
    )
    route = "resource" if destination is not None else "coverage"
    if destination is None:
        destination = next_search(world, tactical, home, home, avoid, scout=True)
    if destination is None:
        return actions
    selected = min(candidates, key=lambda u: (u.pos.distance(destination), u.unit_ref))
    if expedite and posture and len(available) < minimum:
        note(posture, now, "early_scout", minimum, 1, len(available))
    scouts[selected.unit_ref] = {
        "goal": list(destination),
        "start": now,
        "progress": now,
        "best": selected.pos.distance(destination),
        "returning": False,
        "sent": now,
    }
    field[route] = field.get(route, 0) + 1
    claimed.add(selected.unit_ref)
    field["dispatched"] = field.get("dispatched", 0) + 1
    actions.append(order(selected, "attack", destination, "scout"))
    return actions


def _rally(
    field: dict[str, Any], world: GameState, front: list[UnitInstance], events: EventSnapshot | None, enabled: bool
) -> list[Intent]:
    """Divert only a persistently stalled minority, never a split or fighting front."""
    old = field.get("lag", {})
    tracks: dict[str, Any] = {}
    field["lag"] = tracks
    field["diverted"] = []
    if not enabled or len(front) < 6:
        return []
    now = world.game_time
    anchor = main_body(front)
    if anchor is None:
        return []
    actions = []
    for u in front:
        if u.pos.distance(anchor) <= 22 or _risk(u, world, events):
            continue
        row = old.get(u.unit_ref)
        if not row or now < row["since"] or u.pos.distance(Point2(*row["start"])) > 2:
            row = {"since": now, "start": list(u.pos), "attempts": 0}
        tracks[u.unit_ref] = row
        elapsed = now - row["since"]
        if elapsed < 8 or elapsed > 32 or len(field["diverted"]) >= 4:
            continue
        field["diverted"].append(u.unit_ref)
        if elapsed < 8 + row["attempts"] * 8:
            continue
        # A different reachable intermediate waypoint can clear a blocked approach.
        target = anchor
        if row["attempts"] == 1:
            points = field.get("route_points", [])
            near = [Point2(*p) for p in points if 5 <= u.pos.distance(Point2(*p)) <= 30]
            target = min(near, key=lambda p: p.distance(anchor), default=anchor)
        actions.append(order(u, "move", target, "rally"))
        row["attempts"] += 1
        field["rejoins"] = field.get("rejoins", 0) + 1
    return actions


def field_intents(
    executor: FlowRuntimeExecutor, world: GameState, home: Point2 | None, tactical: Any, events: EventSnapshot | None
) -> list[Intent]:
    if home is None:
        return []
    groups = executor.groups
    states = list(executor.strategies.values())
    claimed = {ref for s in states for c in columns(s) for ref in c.get("refs", ())}
    claimed.update(ref for s in states for ref in s.variables.get("_field", {}).get("scouts", {}))
    own = {u.unit_ref: u for u in world.units if u.owner == 0}
    free = {ref: u for ref, u in own.items() if ref in groups.pool.free and ref not in groups.pool.user_leased}
    actions = []
    for s in states:
        if s.ir.source.get("strategy_id") != "sustain_push" and "_field" not in s.variables:
            continue
        gid = next((slot.get("bound_group_id") for slot in s.ir.group_slots if slot["name"] == "main"), None)
        active = bool(
            s.status == "RUNNING"
            and s.ir.source.get("strategy_id") == "sustain_push"
            and s.ir.params.get("adaptive", True)
            and gid in groups.groups
            and groups.get(gid).status == "active"
        )
        front = (
            [
                own[u.unit_ref]
                for u in groups.pool.group_units(str(gid))
                if u.unit_ref in own and u.unit_ref not in groups.pool.user_leased
            ]
            if active
            else []
        )
        d = s.variables.get("_battle", {}).get("decision", {})
        field = s.variables.setdefault("_field", {})
        if active and (field.get("scouts") or s.variables.get("_reinforcement_batch")):
            field["return_point"] = list(_rally_tile(field, world, tactical, home))
        push = bool(
            active
            and s.active_step_id == "attack"
            and d.get("time") == world.game_time
            and d.get("target")
            and (d.get("command") or {}).get("mode") not in {"assemble", "withdraw"}
            and d.get("reason") not in {"defend_home", "local_force_disadvantage"}
            and len(front) >= 6
            and sum(u.hp_ratio for u in front) / len(front) >= 0.6
        )
        posture = current(s, world.game_time, unsafe=not active or bool(d.get("early_defense")))
        minimum = 0
        protected: set[str] = set()
        if active and d:
            # A locally stronger wave can call for help without waiting for all
            # visible contacts to disappear. Small detachments require a quiet route.
            age = world.game_time - s.variables["_battle"].get("attack_since", world.game_time)
            threat = d.get("local_enemy_power", 0)
            relief = (
                push
                and d.get("own_power", 0) >= max(1, threat * 1.25)
                and d.get("reason") != "assemble_against_observed_force"
                and world.game_time >= 120
            )
            normal = (8 if threat > 0 or len(front) < 10 else 3) if relief and age >= 30 else 0
            minimum = support_minimum(posture, normal, relief, age, not threat, len(front))
            if push and (minimum or d.get("reason") == "reinforce_forward"):
                batch_ready = ready_batch(s, groups, str(gid), front, own, claimed, world.game_time, minimum)
                if minimum != normal:
                    ordinary = (
                        ready_batch(s, groups, str(gid), front, own, claimed, world.game_time, normal) if normal else []
                    )
                    if ordinary and not batch_ready:
                        note(posture, world.game_time, "wait_for_column", normal, minimum, len(ordinary))
                    elif batch_ready and not ordinary:
                        note(posture, world.game_time, "earlier_relief", normal, minimum, len(batch_ready))
                protected = {u.unit_ref for u in batch_ready[: minimum or 8]}
        if active:
            field["recent_economy"] = [
                r["point"]
                for r in s.variables.get("_battle", {}).get("sites", {}).values()
                if 0 <= world.game_time - r["at"] <= 60
                and r["type"].endswith(
                    (
                        "/hatchery",
                        "/lair",
                        "/hive",
                        "/nexus",
                        "/command_center",
                        "/orbital_command",
                        "/extractor",
                        "/assimilator",
                        "/refinery",
                    )
                )
            ][:16]
        actions.extend(
            _scouts(
                field,
                world,
                home,
                tactical,
                events,
                free,
                claimed,
                protected,
                front,
                d,
                active,
                push and world.game_time >= 120 and not d.get("early_defense"),
                posture,
            )
        )
        if "route_points" not in field and tactical is not None:
            field["route_points"] = [
                list(p) for p in getattr(tactical, "search_points", ())[:96] if isinstance(p, Point2)
            ]
        actions.extend(
            _rally(field, world, front, events, push and not d.get("focus_ref") and not d.get("local_enemy_power"))
        )
        rally_count = len(field["diverted"])
        cleanup = push and not d.get("leg")
        actions.extend(finishing_orders(s.variables.get("_battle", {}), field, world, tactical, home, front, cleanup))
        if active and d:
            target = Point2(*d["target"]) if d.get("target") else None
            nearby = [
                site
                for site in s.variables["_battle"].get("sites", {}).values()
                if target is not None and target.distance(Point2(*site["point"])) <= 12
            ]
            marching = [c for c in columns(s) if c.get("mode") == "front"]
            d["field"] = {
                "phase": s.active_step_id,
                "front": len(front),
                "reinforcing": sum(len(c["refs"]) for c in marching),
                "columns": len(marching),
                "followers_sent": s.variables.get("_followers_sent", 0),
                "site": "visible" if any(v["at"] == world.game_time for v in nearby) else "memory" if nearby else None,
                "reinforce_min": minimum,
                "scouting": sum(not job["returning"] for job in field["scouts"].values()),
                "returning": sum(job["returning"] for job in field["scouts"].values()),
                "checked": field.get("inspected", 0),
                "launched": field.get("dispatched", 0),
                "scout_outcomes": {
                    k: field.get(k, 0)
                    for k in (
                        "near_buildings",
                        "threat",
                        "timeout",
                        "phase_change",
                        "unavailable",
                        "resource",
                        "coverage",
                    )
                },
                "lagging": rally_count,
                "rally_orders": field.get("rejoins", 0),
            }
    return actions
