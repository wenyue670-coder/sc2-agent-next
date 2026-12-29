"""Race supply providers (B7), extracted from planner.projection for its size budget.

Catalog order is not semantic: the first entry with ``supply_provided > 0`` was
command_center for terran (400 minerals / 15 supply), nexus for protoss, and nothing for
zerg (overlord is a unit).  Roles answer the question the policy is actually asking.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from game import GameCatalog


def supply_provider_for_race(catalog: GameCatalog, race: str) -> tuple[str, str] | None:
    """What raises supply for this race: ``("structure", id)`` or ``("unit", id)``."""
    for entry in catalog.buildings:
        if entry.race == race and "supply" in entry.roles:
            return ("structure", entry.id)
    for entry in catalog.units:
        if entry.race == race and "supply" in entry.roles:
            return ("unit", entry.id)
    return None


def has_pending_supply(
    sim: Any,
    kind: str,
    type_ref: str,
    queued_count: Callable[[str], int],
) -> bool:
    """True when the supply this policy would order is already on its way.

    Without this, a depot takes 21 seconds to finish while the policy fires every simulated
    second: the projection ordered 10 depots in 60s (cap 15 -> 95) instead of one.

    Only OUR explicitly unfinished structure counts.  Enemy/neutral buildings are observed
    state, not our pending production, and ``progress=None`` means "no completion clock"
    (already ready), so neither may suppress a new supply building.
    """
    if kind == "structure":
        return any(
            building.owner == 0
            and building.type_ref == type_ref
            and building.progress is not None
            and 0.0 <= building.progress < 1.0
            for building in sim.buildings
        )
    return queued_count(type_ref) > 0
