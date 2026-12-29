"""Protoss mechanics: warp-in timings, measured rather than guessed (ADR-0036)."""

from __future__ import annotations

from game.catalog import CatalogEntry, GameCatalog
from game.state import GameState

from .base import GenericRaceMechanics

WARP_GATE_RESEARCH = "protoss/warp_gate_research"
WARP_GATE = "protoss/warp_gate"
GATEWAY = "protoss/gateway"
WARP_GATE_GAP = "warp_gate_warp_in_times_unknown"

# MEASURED with tools/measure_warp.py on real matches (AcropolisLE, SC2 Base97579), one
# match per unit: a warp gate was given a warp order every 0.5s and the arrivals were
# timestamped, so each gap is the cooldown rather than a polling artefact.
#
# The number is in the same game-time base the projection advances in, which is the point:
# an "official" figure quoted in a different speed setting would be worse than useless here.
# Same reasoning as LARVA_SPAWN_SECONDS in zerg.py.
#
# All six gateway units are now measured, so model_gaps() falls silent for protoss - but it
# is still computed from the catalog rather than hardcoded to empty: adding a seventh
# gateway unit must bring the warning back, not inherit a stale "we know everything".
#
# The two tiers are real and were the check that this measures something unit-specific
# rather than a fixed artefact: zealot / stalker / adept / sentry land near 23s while the
# templars land near 35s. Had they all matched, the number would have been suspect.
# Measured medians, with the observed spread in brackets. Every unit got its own match.
WARP_IN_SECONDS: dict[str, float] = {
    "protoss/zealot": 23.57,  # 12 gaps, all 23.57
    "protoss/stalker": 23.57,  # 10 gaps, all 23.57
    "protoss/adept": 23.57,  # 10 gaps, all 23.57
    "protoss/sentry": 22.50,  # 11 gaps, 22.50-23.57
    "protoss/high_templar": 35.36,  # 7 gaps, 35.36-36.43
    "protoss/dark_templar": 35.36,  # 7 gaps, 35.36-36.43
}


class ProtossMechanics(GenericRaceMechanics):
    """Protoss production rules.

    Warp gates turn gateway production from a queue into warp-ins on a cooldown, and those
    cooldowns are not build times. The cooldowns are now measured for the units listed in
    WARP_IN_SECONDS; for everything else this class still refuses to invent a number and
    reports a NAMED MODEL GAP instead, which surfaces in Projection.warnings().

    NOT modelled: chrono boost (an operator action with nexus energy).
    """

    race = "protoss"

    def __init__(self) -> None:
        super().__init__("protoss")

    @staticmethod
    def _warps_in(type_: CatalogEntry) -> bool:
        """True for units a warp gate can bring in, i.e. gateway units."""
        return GATEWAY in (type_.produced_by or ())

    def production_time(self, type_: CatalogEntry, state: GameState, catalog: GameCatalog) -> float:
        """Warp cooldown once the research is done, otherwise the gateway build time."""
        if WARP_GATE_RESEARCH in state.upgrades and self._warps_in(type_):
            measured = WARP_IN_SECONDS.get(type_.id)
            if measured is not None:
                return measured
        return self.build_time(type_)

    def model_gaps(self, state: GameState, catalog: GameCatalog) -> list[str]:
        """Report the gap only for warp-in units whose cooldown is still unmeasured."""
        if WARP_GATE_RESEARCH not in state.upgrades:
            return []
        for entry in catalog.units:
            if self._warps_in(entry) and entry.id not in WARP_IN_SECONDS:
                return [WARP_GATE_GAP]
        return []
