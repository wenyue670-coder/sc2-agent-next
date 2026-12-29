"""mechanics: race-specific production/build/tech mechanics and layer computation."""

from .base import GenericRaceMechanics, LayerComputer, RaceMechanics
from .protoss import ProtossMechanics
from .terran import TerranMechanics
from .zerg import ZergMechanics

RACES = ("terran", "protoss", "zerg")


def get_mechanics(race: str) -> RaceMechanics:
    """Mechanics for a race.

    Each race has its own class: terran pins the catalog-driven baseline, zerg adds the larva
    economy and protoss reports the warp-gate data gap (ADR-0036).  Callers must never hardcode
    one race's mechanics for another - that is how a protoss or zerg game ended up projected
    with terran rules.
    """
    if race not in RACES:
        raise ValueError(f"unknown race: {race!r}")
    if race == "terran":
        return TerranMechanics()
    if race == "zerg":
        return ZergMechanics()
    return ProtossMechanics()


__all__ = [
    "RACES",
    "GenericRaceMechanics",
    "LayerComputer",
    "ProtossMechanics",
    "RaceMechanics",
    "TerranMechanics",
    "ZergMechanics",
    "get_mechanics",
]
