"""Structured current-frame constraint checks.

The validator combines game/mechanics (what is needed) and tactical_map (where
it can go).  It never simulates the future and never depends on SC2.
"""

from __future__ import annotations

from game.catalog import GameCatalog
from game.coordinates import Placement
from game.state import BuildingInstance, GameState
from mechanics.base import RaceMechanics


class ConstraintError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        type_ref: str | None = None,
        placement: Placement | None = None,
    ):
        self.code = code
        self.message = message
        self.type_ref = type_ref
        self.placement = placement
        super().__init__(f"{code}: {message}")


class PlacementError(ConstraintError):
    pass


class ConstraintValidator:
    def __init__(self, catalog: GameCatalog, mechanics: RaceMechanics):
        self.catalog = catalog
        self.mechanics = mechanics

    def can_build(
        self,
        state: GameState,
        type_id: str,
        placement: Placement | None = None,
        existing_placements: list[Placement] | None = None,
    ) -> list[ConstraintError]:
        ok, problems = self.mechanics.can_build(state, self.catalog, type_id, placement)
        errors = [ConstraintError("CANNOT_BUILD", p, type_ref=type_id, placement=placement) for p in problems]
        if placement is None:
            return errors
        all_placements = list(existing_placements or [])
        all_placements.extend(b.placement for b in state.buildings if b.placement is not None)
        if not self._placement_available(placement, all_placements):
            errors.append(
                PlacementError(
                    "PLACEMENT_OVERLAP",
                    f"placement {placement.tl} overlaps existing footprint",
                    type_ref=type_id,
                    placement=placement,
                )
            )
        return errors

    def can_train(
        self,
        state: GameState,
        type_id: str,
        producer: BuildingInstance | None = None,
    ) -> list[ConstraintError]:
        ok, problems = self.mechanics.can_train(state, self.catalog, type_id, producer)
        return [ConstraintError("CANNOT_TRAIN", p, type_ref=type_id) for p in problems]

    def _placement_available(self, placement: Placement, existing: list[Placement]) -> bool:
        return not any(placement.overlaps(p) for p in existing if p.resolved)
