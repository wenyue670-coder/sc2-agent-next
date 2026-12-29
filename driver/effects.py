"""Only transient hazards actually delivered with this observation."""

from math import isfinite
from typing import Any

from game import Point2

RADII = {
    "PSISTORMPERSISTENT": 1.75,
    "RAVAGERCORROSIVEBILECP": 1.0,
    "LIBERATORTARGETMORPHDELAYPERSISTENT": 5.0,
    "LIBERATORTARGETMORPHPERSISTENT": 5.0,
    "LURKERMP": 0.85,
    "NUKEPERSISTENT": 8.0,
}


def hazards(bot: Any) -> tuple[tuple[str, Point2, float], ...]:
    records = set()
    for effect in getattr(bot.state, "effects", ()) or ():
        name = getattr(effect.id, "name", str(effect.id))
        if name not in RADII or name.startswith("LIBERATOR") and getattr(effect, "is_mine", False):
            continue
        for pos in effect.positions:
            if isfinite(pos.x) and isfinite(pos.y):
                records.add((name, float(pos.x), float(pos.y)))
    return tuple((k, Point2(x, y), RADII[k]) for k, x, y in sorted(records))
