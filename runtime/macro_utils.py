"""Small pure helpers shared by the macro planner and its candidate collector (T16).

These were private helpers inside ``runtime.macro`` before the relocation; the names are
kept unchanged and re-exported from ``runtime.macro`` so existing imports keep working.
This module depends only on ``game`` types, so both ``runtime.macro`` and
``runtime.macro_candidates`` can use it without an import cycle.
"""

from __future__ import annotations

from typing import Any

from game.catalog import GameCatalog
from game.events import Intent
from game.state import BuildingInstance, Point2, UnitInstance


def automatic_worker_available(worker: UnitInstance) -> bool:
    """Only idle/mining workers can be reassigned by the automatic scheduler."""
    return not worker.flags & {"construction_busy", "harvest_exit_obstructed"} and all(
        str(order.get("ability", "")).upper().startswith("HARVEST_") for order in worker.orders
    )


def _building_center(building: BuildingInstance) -> Point2:
    placement = building.placement
    if placement is not None and placement.resolved and placement.tl is not None and placement.br is not None:
        return Point2(
            (placement.tl.x + placement.br.x + 1) / 2.0,
            (placement.tl.y + placement.br.y + 1) / 2.0,
        )
    return Point2(0, 0)


def _mineral_cost(catalog: GameCatalog, type_ref: str) -> int:
    try:
        return int(catalog.resolve(type_ref).costs.get("minerals", 0))
    except KeyError:
        return 0


def _can_afford(catalog: GameCatalog, player: Any, type_ref: str) -> bool:
    try:
        entry = catalog.resolve(type_ref)
    except KeyError:
        return False
    minerals = int(getattr(player, "minerals", 0))
    vespene = int(getattr(player, "vespene", 0))
    return minerals >= int(entry.costs.get("minerals", 0)) and vespene >= int(entry.costs.get("vespene", 0))


def _is_idle(building: BuildingInstance) -> bool:
    return not building.production.get("queue")


def _build_near(
    type_ref: str,
    anchor: BuildingInstance,
    worker: UnitInstance,
) -> Intent:
    center = _building_center(anchor)
    target = Point2(center.x + 3.0, center.y + 3.0)
    return Intent(
        kind="build",
        type_ref=type_ref,
        target=target,
        unit_refs=(worker.unit_ref,),
        reason="macro",
    )
