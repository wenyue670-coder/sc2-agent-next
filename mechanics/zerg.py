"""Zerg mechanics: the larva economy the catalog cannot express (ADR-0036).

Everything else stays catalog-driven in `GenericRaceMechanics`; only the rules that have no place
in the catalog live here.
"""

from __future__ import annotations

from game.catalog import CatalogEntry, GameCatalog
from game.state import GameState

from .base import GenericRaceMechanics

# One larva per hatchery-tier town hall every LARVA_SPAWN_SECONDS, up to LARVA_PER_HATCHERY
# idle larvae per town hall.
#
# MEASURED with tools/measure_mechanics.py on a real zerg match (AcropolisLE, auto-macro on
# so larvae were consumed continuously and the hatchery never sat at its cap): 12 consecutive
# spawn gaps alternating 9.8 / 10.0 game seconds, median 9.8. The previous 11.0 was a
# community figure and was too slow. The cap was confirmed in the same run - a fresh match
# opens with exactly 3 larvae and holds at 3.
LARVA_SPAWN_SECONDS = 9.9
LARVA_PER_HATCHERY = 3
# Units whose production ability starts with this come out of a larva.
LARVA_ABILITY_PREFIX = "LARVATRAIN"
LARVA_KEY = "larva"
# Type name the driver reports for larvae (see initial_production_resources).
LARVA_TYPE_NAME = "larva"
LARVA_TIMER_KEY = "larva_timer"


class ZergMechanics(GenericRaceMechanics):
    """Zerg production rules.

    Modelled: larva supply per town hall, larva consumption per order, one larva becoming two
    zerglings, and a drone being consumed to start a building.

    The larvae a live game already has are now read from the snapshot rather than assumed
    to be zero (measured: a match opens with 3).

    NOT modelled (deliberately, see ADR-0036): queen inject, an operator action with energy
    bookkeeping.
    """

    race = "zerg"

    def __init__(self) -> None:
        super().__init__("zerg")

    @staticmethod
    def _is_larva_unit(type_: CatalogEntry) -> bool:
        ability = (type_.production_ability or "").upper()
        return ability.startswith(LARVA_ABILITY_PREFIX)

    def _hatcheries(self, state: GameState, catalog: GameCatalog) -> int:
        count = 0
        for building in state.buildings:
            if building.owner != 0:
                continue
            if building.progress is not None and building.progress < 1.0:
                continue
            try:
                entry = catalog.resolve(building.type_ref)
            except KeyError:
                continue
            if "town_hall" in entry.roles:
                count += 1
        return count

    def initial_production_resources(self, state: GameState, catalog: GameCatalog) -> dict[str, float]:
        """Seed the larva pool from the larvae the game actually has right now.

        Measured on a real match (tools/measure_mechanics.py, AcropolisLE): a zerg game
        opens with 3 larvae and holds at 3, matching LARVA_PER_HATCHERY. Starting from 0
        made the projection blind to roughly the first LARVA_SPAWN_SECONDS * 3 seconds of
        zerg production.

        The catalog has no larva entry (its schema only admits worker/army/structure/
        addon/upgrade), so the driver reports larvae as unknown/larva. Matching on the
        suffix keeps this correct either way, should a larva type ever be catalogued.
        """
        larva = sum(
            1 for unit in state.units if unit.owner == 0 and unit.type_ref.rsplit("/", 1)[-1] == LARVA_TYPE_NAME
        )
        if larva <= 0:
            return {}
        cap = self._hatcheries(state, catalog) * LARVA_PER_HATCHERY
        return {LARVA_KEY: float(min(larva, cap)) if cap > 0 else float(larva)}

    def advance_production_resources(
        self,
        state: GameState,
        catalog: GameCatalog,
        resources: dict[str, float],
        dt: float,
    ) -> None:
        hatcheries = self._hatcheries(state, catalog)
        if hatcheries <= 0:
            return
        cap = float(hatcheries * LARVA_PER_HATCHERY)
        larva = min(resources.get(LARVA_KEY, 0.0), cap)
        timer = resources.get(LARVA_TIMER_KEY, 0.0) + dt * hatcheries
        while timer >= LARVA_SPAWN_SECONDS and larva < cap:
            larva += 1.0
            timer -= LARVA_SPAWN_SECONDS
        if larva >= cap:
            # While capped, spawning is paused rather than banked: otherwise spending one larva
            # would instantly refund a queue of stored seconds.
            timer = min(timer, LARVA_SPAWN_SECONDS)
        resources[LARVA_KEY] = larva
        resources[LARVA_TIMER_KEY] = timer

    def train_blockers(
        self,
        state: GameState,
        catalog: GameCatalog,
        type_: CatalogEntry,
        resources: dict[str, float],
    ) -> list[str]:
        if self._is_larva_unit(type_) and resources.get(LARVA_KEY, 0.0) < 1.0:
            return ["no larva available"]
        return []

    def consume_for_train(self, type_: CatalogEntry, resources: dict[str, float]) -> None:
        if self._is_larva_unit(type_):
            resources[LARVA_KEY] = max(0.0, resources.get(LARVA_KEY, 0.0) - 1.0)

    def units_per_train(self, type_: CatalogEntry) -> int:
        """One larva becomes two zerglings.

        This is not a guess: the catalog prices a zergling order at 50 minerals and 1 supply,
        which is the pair.  Reading that entry as a single unit would double the real cost of
        every zergling in the projection.
        """
        if type_.id == "zerg/zergling":
            return 2
        return 1

    def build_consumes_worker(self) -> bool:
        """Zerg buildings are morphed drones, so starting one costs a worker."""
        return True
