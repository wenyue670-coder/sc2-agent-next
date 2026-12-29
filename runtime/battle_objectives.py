"""Bounded objective refresh using observed enemies and existing map landmarks."""

from collections.abc import Mapping, Sequence
from math import ceil, floor, isfinite
from typing import Any

from game import GameState, GridPos, Point2, UnitInstance

from .search_coverage import unseen_patches


def position_visible_now(world: GameState, goal: Point2) -> bool:
    visibility = world.map_layers.get("visibility")
    return (
        visibility is not None
        and all(isfinite(v) for v in goal)
        and 0 <= goal.x < visibility.width
        and 0 <= goal.y < visibility.height
        and visibility.get(GridPos(floor(goal.x), floor(goal.y))) == 2
    )


def area_visible_now(world: GameState, goal: Point2) -> bool:
    """Current vision over a bounded area is evidence about a position, not a kill."""
    visibility = world.map_layers.get("visibility")
    if visibility is None or not isfinite(goal.x) or not isfinite(goal.y):
        return False
    # Absence without current vision is unknown. Check an area, not one visible tile.
    return all(
        0 <= x < visibility.width and 0 <= y < visibility.height and visibility.get(GridPos(x, y)) == 2
        for y in range(floor(goal.y) - 8, floor(goal.y) + 9)
        for x in range(floor(goal.x) - 8, floor(goal.x) + 9)
        if Point2(x, y).distance(goal) <= 8
    )


def _landmarks(tactical: Any, goal: Point2, home: Point2) -> list[Point2]:
    regions = getattr(tactical, "regions", {})
    names = ["enemy_natural", *sorted(name for name in regions if name.startswith("choke_")), "natural"]
    points: list[Point2] = []
    candidates = [tactical.region_center(name) for name in names if name in regions]
    candidates.extend(getattr(tactical, "search_points", ()))
    for point in candidates:
        if (
            isinstance(point, Point2)
            and isfinite(point.x)
            and isfinite(point.y)
            and point.distance(goal) > 12
            and point.distance(home) > 20
            and all(point.distance(p) > 12 for p in points)
        ):
            points.append(point)
            if len(points) == 96:
                break
    return points


def refresh_objective(
    memory: dict[str, Any],
    world: GameState,
    front: Sequence[UnitInstance],
    center: Point2,
    home: Point2,
    goal: Point2,
    proposed: Point2,
    observed: Mapping[str, dict[str, Any]],
    tactical: Any,
) -> tuple[Point2, dict[str, Any]]:
    now = world.game_time
    record: dict[str, Any] = memory.setdefault("_objective", {})
    if now < record.get("updated_at", now):
        record.clear()
    record["updated_at"] = now
    visits = [v for v in record.get("visits", []) if 0 <= now - v["time"] < 90][-8:]
    record["visits"] = visits
    distance = center.distance(goal)
    key = [goal.x, goal.y]
    info = {"objective_status": "approaching", "evaluated_objective": key, "objective_visible_empty": False}
    if record.get("watch_goal") != key:
        record.update(
            watch_goal=key, arrived_since=None, best_distance=distance, progress_at=now, coverage_failed_target=None
        )
    if distance < record["best_distance"] - 1.5:
        record.update(best_distance=distance, progress_at=now)
    # Workers and zero-weapon buildings still occupy an objective. Do not infer
    # clearance merely because the combat heuristic assigns them zero power.
    nearby = [r for r in observed.values() if goal.distance(Point2(r["x"], r["y"])) <= 12]
    uncertain = any(r.get("position_disconfirmed", False) for r in nearby)
    contacts = [r for r in nearby if not r.get("position_disconfirmed", False)]
    # An old/unknown contact remains blocking. Only a currently confirmed unarmed
    # flyer may use the existing bounded dwell, without claiming the area empty.
    if any(not (r.get("noncombat_flyer", False) and r["time"] == now) for r in contacts):
        record.update(arrived_since=None, progress_at=now)
        return goal, {**info, "objective_status": "enemy_at_objective"}
    near = center.distance(goal) <= 12 and sum(u.pos.distance(goal) <= 18 for u in front) >= max(
        3, ceil(len(front) * 0.6)
    )
    coverage_goal = record.get("coverage_target") == key
    if coverage_goal:
        near = (
            center.distance(goal) <= 6
            and sum(u.pos.distance(goal) <= 10 for u in front) >= max(3, ceil(len(front) * 0.6))
            and position_visible_now(world, goal)
        )
    noncombat = bool(contacts)
    empty = near and not noncombat and not uncertain and area_visible_now(world, goal)
    mode = "noncombat" if noncombat else ("visible" if empty else "unknown")
    if near:
        if record.get("arrived_since") is None or record.get("dwell_mode") != mode:
            record.update(arrived_since=now, dwell_mode=mode)
    else:
        record.update(arrived_since=None, dwell_mode=None)
    waited = now - record["arrived_since"] if record.get("arrived_since") is not None else 0
    stalled = record.get("probe_target") == key and now - record["progress_at"] >= 40
    status = "observing_noncombat" if noncombat else ("observing_empty" if empty else "observing_unknown")
    if not near:
        status = (
            record.get("selection_status", "approaching") if record.get("selected_target") == key else "approaching"
        )
    info.update(objective_status=status, objective_visible_empty=empty)
    # A reached map search site needs only a short current-tile probe. Partial
    # surrounding vision remains explicitly unknown; no clearance is inferred.
    visibility = world.map_layers.get("visibility")
    mapped = coverage_goal or any(goal.distance(p) <= 2.5 for p in getattr(tactical, "search_points", ()))
    seen_tile = visibility is not None and visibility.get(GridPos(floor(goal.x), floor(goal.y))) == 2
    dwell = 3 if mapped and seen_tile else (5 if uncertain else (10 if empty else 20))
    switch_delay = 3 if coverage_goal else 10
    if (waited < dwell and not stalled) or now - record.get("last_switch", float("-inf")) < switch_delay:
        return goal, info
    # Preserve the existing score-based proposal when it names actual recent
    # enemy economy. Otherwise probe a finite existing landmark, never a made-up point.
    known = proposed.distance(goal) > 12 and any(
        proposed.distance(Point2(r["x"], r["y"])) < 1
        and not r.get("position_disconfirmed", False)
        and (r["building"] or r["type"].endswith(("/scv", "/drone", "/probe")))
        for r in observed.values()
    )
    # A full round survives the short UI visit trail. Attempted means inspected or
    # timed out, never "cleared". Exhaustion waits before a new fog recheck round.
    attempted = record.setdefault("search_attempted", [])
    if now - record.get("exhausted_at", now) >= 90:
        attempted = record["search_attempted"] = []
        record.pop("exhausted_at", None)
        record["search_round"] = record.get("search_round", 0) + 1
    choices = (
        [proposed]
        if known
        else [
            point
            for point in _landmarks(tactical, goal, home)
            if all(point.distance(Point2(*p)) > 12 for p in attempted)
        ]
    )
    deferred = [r for r in record.get("deferred_patches", []) if 0 <= now - r["time"] < 60][-16:]
    if stalled and coverage_goal and record.get("coverage_failed_target") != key:
        deferred = [*deferred, {"point": key, "time": now}][-16:]
        record["coverage_failed_target"] = key
    record["deferred_patches"] = deferred
    local_patch, other_patch, coverage_info = unseen_patches(world, tactical, center, deferred)
    info.update(coverage_info)
    resources = getattr(tactical, "resource_search_points", ())
    resource_choices = [p for p in choices if any(p.distance(r) <= 2.5 for r in resources)]
    patch = None if known else (local_patch if local_patch is not None else (None if resource_choices else other_patch))
    if patch is not None:
        choices = [patch]
    if not choices:
        record.setdefault("exhausted_at", now)
        return goal, {
            **info,
            "objective_status": "search_deferred" if coverage_info.get("coverage_unseen", 0) else "search_exhausted",
        }
    if patch is None and not known and bool(getattr(tactical, "search_points", ())):
        resources = getattr(tactical, "resource_search_points", ())
        choices.sort(
            key=lambda p: (
                area_visible_now(world, p),
                not any(p.distance(r) <= 2.5 for r in resources),
                center.distance(p),
            )
        )
    chosen = choices[0]
    record["coverage_target"] = list(chosen) if patch is not None else None
    if patch is not None and list(chosen) == key:
        record.update(watch_goal=None, progress_at=now)
    if not known:
        for point in (key, list(chosen)):
            if all(Point2(*point).distance(Point2(*p)) > 12 for p in attempted):
                attempted.append(point)
        record["search_attempted"] = attempted[-100:]
        record.pop("exhausted_at", None)
    status = (
        "retarget_observed"
        if known
        else ("search_noncombat" if noncombat else ("search_visible_empty" if empty else "search_unconfirmed"))
    )
    if stalled:
        status = "search_stalled_unknown"
    if patch is not None:
        status = "search_unseen"
    record["visits"] = [*visits, {"point": key, "time": now, "status": status}][-8:]
    record.update(
        last_switch=now,
        probe_target=None if known else [chosen.x, chosen.y],
        selected_target=[chosen.x, chosen.y],
        selection_status=status,
    )
    return chosen, {**info, "objective_status": status}
