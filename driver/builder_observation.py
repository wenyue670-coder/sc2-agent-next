"""Current native builder-start observations; no orders or worker reassignment."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from game import RawGameState

_OWN_FLAGS = frozenset({"builder_start_observed", "harvest_exit_obstructed", "construction_busy"})


def with_builder_flags(bot: Any, raw: RawGameState) -> RawGameState:
    native = {str(u.tag): u for u in getattr(bot, "units", ())}
    # Read native positions/radii once, then use scalar squared distances for workers.
    obstacles = []
    for group in ("structures", "mineral_field", "vespene_geyser", "destructables", "units"):
        for obstacle in getattr(bot, group, ()):
            pos = getattr(obstacle, "position", None)
            if pos is not None and not getattr(obstacle, "is_flying", False):
                obstacles.append(
                    (
                        getattr(obstacle, "tag", None),
                        float(pos.x),
                        float(pos.y),
                        float(getattr(obstacle, "radius", 0.0)),
                    )
                )
    units = []
    for unit in raw.units:
        worker = native.get(unit.unit_ref)
        if unit.owner != 0 or unit.type_ref != "terran/scv" or worker is None:
            units.append(unit)
            continue
        flags = set(unit.flags - _OWN_FLAGS)
        flags.add("builder_start_observed")
        if getattr(worker, "is_constructing_scv", False):
            flags.add("construction_busy")
        if getattr(worker, "is_collecting", False):
            pos = worker.position
            body = float(getattr(worker, "radius", 0.375))
            for tag, x, y, radius in obstacles:
                clearance = radius + body - 1 / 32
                if tag != worker.tag and clearance > 0 and (pos.x - x) ** 2 + (pos.y - y) ** 2 < clearance**2:
                    flags.add("harvest_exit_obstructed")
                    break
        units.append(replace(unit, flags=frozenset(flags)))
    return replace(raw, units=tuple(units))
