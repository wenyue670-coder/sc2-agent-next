"""Local, bounded attack-point corrections for currently seen enemy economy.

This is not a path/safety guarantee. Unknown contacts, current combat, damage and
existing defence/withdrawal take priority; no visibility, death or lease is changed.
"""

from collections.abc import Mapping, Sequence
from math import ceil, floor, hypot, isfinite
from typing import Any

from game import BuildingInstance, GameCatalog, GameState, GridPos, Point2, UnitInstance

from .battle_strength import effective_power


def _point(entity: UnitInstance | BuildingInstance) -> Point2 | None:
    return entity.pos if isinstance(entity, UnitInstance) else entity.placement.center


def _economy(entity: UnitInstance | BuildingInstance, catalog: GameCatalog) -> bool:
    profile = entity.combat
    if entity.hp <= 0 or profile is None or profile.flying:
        return False
    try:
        entry = catalog.resolve(entity.type_ref)
    except KeyError:
        return False
    if isinstance(entity, UnitInstance):
        return "worker" in entry.roles and "caster" not in entry.roles
    return (
        entry.kind == "structure" and "attack" not in entry.capabilities and profile.ground_dps == profile.air_dps == 0
    )


def _in_range(unit: UnitInstance, enemy: UnitInstance | BuildingInstance) -> bool:
    point = _point(enemy)
    if point is None or unit.combat is None:
        return False
    distance = unit.pos.distance(point)
    if isinstance(enemy, BuildingInstance) and enemy.placement.tl is not None and enemy.placement.br is not None:
        tl, br = enemy.placement.tl, enemy.placement.br
        distance = hypot(
            max(tl.x - unit.pos.x, 0, unit.pos.x - br.x - 1), max(tl.y - unit.pos.y, 0, unit.pos.y - br.y - 1)
        )
    # Preserve an existing engagement, including approximate unit collision radius.
    return unit.combat.ground_dps > 0 and distance <= unit.combat.ground_range + 1


def pursue_visible_economy(
    memory: dict[str, Any],
    world: GameState,
    front: Sequence[UnitInstance],
    center: Point2,
    goal: Point2,
    observed: Mapping[str, dict[str, Any]],
    catalog: GameCatalog,
) -> tuple[Point2, dict[str, Any]] | None:
    now = world.game_time
    if (
        len(front) < 4
        or sum(u.hp_ratio for u in front) / len(front) < 0.5
        or now - memory.get("_pursuit_damage_at", float("-inf")) < 5
        or center.distance(goal) > 12
        or sum(u.pos.distance(goal) <= 18 for u in front) < max(3, ceil(len(front) * 0.6))
    ):
        return None
    fighters = [u for u in front if u.combat is not None and u.combat.ground_dps > 0]
    if len(fighters) < max(3, ceil(len(front) * 0.6)):
        return None
    current: dict[str, UnitInstance | BuildingInstance] = {u.unit_ref: u for u in world.units if u.owner not in (0, -1)}
    current.update({b.building_ref: b for b in world.buildings if b.owner not in (0, -1)})
    economic = {ref: e for ref, e in current.items() if _economy(e, catalog)}
    if any(not all(isfinite(r[k]) for k in ("x", "y", "power")) for r in observed.values()):
        return None
    if any(_in_range(u, e) for e in economic.values() for u in fighters):
        return None
    record = memory.get("_pursuit", {})
    if record.get("target") != list(goal) or now < record.get("updated_at", now):
        record = {}
    selected = economic.get(record.get("ref"))
    if selected is not None:
        selected_point = _point(selected)
        if selected_point is not None and selected_point.distance(goal) <= 2.5:
            return None
    anchor = Point2(*record["anchor"]) if record else goal
    power = sum(effective_power(u, catalog) for u in front)

    def safe(point: Point2) -> bool:
        nearby = {
            ref: r
            for ref, r in observed.items()
            if min(center.distance(Point2(r["x"], r["y"])), point.distance(Point2(r["x"], r["y"]))) <= 19
        }
        # Stale and unknown non-economic contacts cannot become a safe corridor.
        if any(
            not (r["time"] == now and (ref in economic or r.get("noncombat_flyer", False))) for ref, r in nearby.items()
        ):
            return False
        for origin in (center, point):
            enemy = sum(
                r["power"] * (1.15 if now - r["time"] > 1 else 1)
                for r in observed.values()
                if origin.distance(Point2(r["x"], r["y"])) <= 19
            )
            if power < enemy * 1.3:
                return False
        return True

    choices = []
    visibility = world.map_layers.get("visibility")
    for ref, entity in economic.items():
        point = _point(entity)
        if point is None or not all(isfinite(v) for v in point):
            continue
        if point.distance(anchor) > 19 or point.distance(center) > 19 or point.distance(goal) <= 2.5:
            continue
        if visibility is not None and not (
            0 <= point.x < visibility.width
            and 0 <= point.y < visibility.height
            and visibility.get(GridPos(floor(point.x), floor(point.y))) == 2
        ):
            continue
        if safe(point):
            choices.append((ref, point))
    if not choices or now - record.get("updated_at", float("-inf")) < 5:
        return None
    ref, point = min(choices, key=lambda item: (item[0] != record.get("ref"), center.distance(item[1]), item[0]))
    memory["_pursuit"] = {"ref": ref, "anchor": list(anchor), "target": list(point), "updated_at": now}
    objective = memory.get("_objective")
    if objective is not None:
        objective.update(arrived_since=None, dwell_mode=None)
    return point, {
        "objective_status": "pursue_visible_economy",
        "evaluated_objective": list(goal),
        "objective_visible_empty": False,
    }
