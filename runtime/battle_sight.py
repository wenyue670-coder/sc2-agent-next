"""Reconcile per-strategy enemy tracks against current visibility."""

from typing import Any

from game import BuildingInstance, GameState, Point2, UnitInstance

from .battle_objectives import area_visible_now, position_visible_now
from .battle_strength import effective_power


def point(record: dict[str, Any]) -> Point2:
    return Point2(record["x"], record["y"])


def track(
    memory: dict[str, Any], world: GameState, catalog: Any, adaptive_composition: bool
) -> dict[str, dict[str, Any]]:
    now = world.game_time
    observed: dict[str, dict[str, Any]] = memory.setdefault("observed", {})
    # Position memory is explicitly uncertain and expires; it is not inserted into
    # GameState. Current own/neutral identities invalidate former hostile entries.
    non_hostile = {u.unit_ref for u in world.units if u.owner in (0, -1)} | {
        b.building_ref for b in world.buildings if b.owner in (0, -1)
    }
    for ref in non_hostile:
        observed.pop(ref, None)
    entities: list[tuple[str, UnitInstance | BuildingInstance, Point2 | None]] = [
        (u.unit_ref, u, u.pos) for u in world.units if u.owner not in (0, -1)
    ]
    entities += [(b.building_ref, b, b.placement.center) for b in world.buildings if b.owner not in (0, -1)]
    armored = 0
    for ref, entity, pos in entities:
        noncombat_flyer = False
        try:
            entry = catalog.resolve(entity.type_ref)
            armored += (
                isinstance(entity, UnitInstance)
                and "armored" in entry.tags
                and "ground" in entry.tags
                and "army" in entry.roles
            )
            noncombat_flyer = (
                isinstance(entity, UnitInstance)
                and entity.combat is not None
                and entity.combat.flying
                and entity.combat.ground_dps == entity.combat.air_dps == 0
                and entry.kind == "army"
                and "fly" in entry.capabilities
                and "attack" not in entry.capabilities
                and not {"worker", "caster"}.intersection(entry.roles)
            )
        except KeyError:
            pass
        if pos is None:
            continue
        observed[ref] = {
            "x": pos.x,
            "y": pos.y,
            "time": now,
            "power": effective_power(entity, catalog),
            "type": entity.type_ref,
            "building": not isinstance(entity, UnitInstance),
            "known_weapon": entity.combat is not None,
            "noncombat_flyer": noncombat_flyer,
        }
    if adaptive_composition and armored >= 2:
        memory["anti_armor_until"] = now + 180
    current_refs = {ref for ref, _, _ in entities}
    # Reconcile an absent identity only when its old area is currently visible.
    # Fog remains uncertain; dropping a position does not create a death event.
    observed = {
        ref: r
        for ref, r in observed.items()
        if 0 <= now - r["time"] <= 20 and (ref in current_refs or not area_visible_now(world, point(r)))
    }
    # Disprove an old coordinate using current vision, without asserting death or
    # suppressing its uncertainty/strength. Reobservation rebuilds the record.
    for ref, record in observed.items():
        if ref not in current_refs and position_visible_now(world, point(record)):
            record["position_disconfirmed"] = True
    memory["observed"] = observed

    return observed
