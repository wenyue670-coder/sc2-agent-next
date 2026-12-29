"""Confirm a stalled, currently visible unknown contact using a bounded tag attack.

Unknown identity and observed strength remain intact. A failed confirmation is
backed off, never converted into a kill, harmless classification or cleared area.
"""

from collections.abc import Mapping, Sequence
from math import ceil, floor, isfinite
from typing import Any

from game import GameCatalog, GameState, GridPos, Point2, UnitInstance

from .battle_strength import effective_power


def contact_focus(
    memory: dict[str, Any],
    world: GameState,
    front: Sequence[UnitInstance],
    center: Point2,
    goal: Point2,
    observed: Mapping[str, dict[str, Any]],
    catalog: GameCatalog,
) -> str | None:
    now = world.game_time
    record: dict[str, Any] = memory.setdefault("_contact_focus", {})
    if now < record.get("updated_at", now):
        record.clear()
    record["updated_at"] = now
    majority = max(3, ceil(len(front) * 0.6))
    if (
        len(front) < 4
        or sum(u.hp_ratio for u in front) / len(front) < 0.5
        or center.distance(goal) > 12
        or sum(u.pos.distance(goal) <= 18 for u in front) < majority
        or now - memory.get("_pursuit_damage_at", float("-inf")) < 5
    ):
        record.pop("ref", None)
        return None
    visibility = world.map_layers.get("visibility")
    choices = []
    own_power = sum(effective_power(u, catalog) for u in front)
    for enemy in world.units:
        if enemy.owner in (0, -1) or enemy.hp <= 0 or enemy.combat is None or enemy.combat.flying:
            continue
        try:
            catalog.resolve(enemy.type_ref)
        except KeyError:
            pass
        else:
            continue
        point = enemy.pos
        if not all(isfinite(v) for v in point) or point.distance(goal) > 12 or point.distance(center) > 19:
            continue
        if visibility is not None and not (
            0 <= point.x < visibility.width
            and 0 <= point.y < visibility.height
            and visibility.get(GridPos(floor(point.x), floor(point.y))) == 2
        ):
            continue
        if (
            sum(
                u.combat is not None and u.combat.ground_dps > 0 and u.pos.distance(point) <= u.combat.ground_range + 1
                for u in front
            )
            < majority
        ):
            continue
        relevant = [
            r
            for r in observed.values()
            if min(center.distance(Point2(r["x"], r["y"])), point.distance(Point2(r["x"], r["y"]))) <= 19
        ]
        if any(not isfinite(r["power"]) for r in relevant) or own_power < 1.3 * sum(
            r["power"] * (1.15 if now - r["time"] > 1 else 1) for r in relevant
        ):
            continue
        if record.get("backoff_ref") == enemy.unit_ref and now < record.get("retry_at", 0):
            continue
        choices.append(enemy)
    if not choices:
        record.pop("ref", None)
        return None
    enemy = min(choices, key=lambda u: (u.unit_ref != record.get("ref"), center.distance(u.pos), u.unit_ref))
    health = enemy.hp + enemy.combat.shields if enemy.combat is not None else enemy.hp
    if record.get("ref") != enemy.unit_ref:
        record.update(ref=enemy.unit_ref, health=health, progress_at=now, active=False)
    if health < record["health"]:
        record.update(progress_at=now)
    record["health"] = health
    if not record["active"] and now - record["progress_at"] >= 10:
        record.update(active=True, progress_at=now)
    elif record["active"] and now - record["progress_at"] >= 20:
        record.update(active=False, backoff_ref=enemy.unit_ref, retry_at=now + 60)
        record.pop("ref", None)
        return None
    return enemy.unit_ref if record["active"] else None
