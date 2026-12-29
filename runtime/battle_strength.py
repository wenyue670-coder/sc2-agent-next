"""A bounded ground-battle heuristic, not a combat simulator.

Uses observed base DPS/range, remaining HP and shields. Armor, bonus damage,
splash, spell casting, terrain and exact upgrade effects remain unmodeled.
"""

from math import ceil, sqrt

from game import Point2
from game.catalog import GameCatalog
from game.state import BuildingInstance, UnitInstance


def effective_power(entity: UnitInstance | BuildingInstance, catalog: GameCatalog) -> float:
    if entity.hp <= 0 or (entity.progress is not None and entity.progress < 1):
        return 0.0
    profile = entity.combat
    if profile is not None:
        return sqrt((entity.hp + profile.shields) * profile.ground_dps) * (1 + min(10, profile.ground_range) * 0.06)
    # Old/offline snapshots lack weapon data. Keep an explicitly approximate cost
    # proxy, rather than quietly declaring an unknown hostile harmless.
    try:
        entry = catalog.resolve(entity.type_ref)
    except KeyError:
        return max(30.0, sqrt(entity.hp * 20))
    if "attack" not in entry.capabilities:
        return 0.0
    cost = entry.costs["minerals"] + 1.5 * entry.costs["vespene"]
    return sqrt(entity.hp * max(5, cost / 6)) * 1.3


def main_body(front: list[UnitInstance]) -> Point2 | None:
    """Anchor on a real ally when a clear majority is together and a minority is far behind."""
    if len(front) < 6:
        return None
    mid = len(front) // 2
    median = Point2(sorted(u.pos.x for u in front)[mid], sorted(u.pos.y for u in front)[mid])
    bulk = [u for u in front if u.pos.distance(median) <= 12]
    if len(bulk) < ceil(0.65 * len(front)):
        return None
    anchor = min(bulk, key=lambda u: (u.pos.distance(median), u.unit_ref)).pos
    return anchor if any(u.pos.distance(anchor) > 22 for u in front) else None
