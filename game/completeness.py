"""Executable GameState completeness checklist (M1-7).

Planner contract (ADR-0003 §2): a missing required field raises
``INCOMPLETE_INITIAL_STATE`` and names the field; no guessing, no hidden default
opening. This module is the single checklist used by planner and by offline initial
state importers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .state import GameState, RawGameState


@dataclass(frozen=True, slots=True)
class IncompleteInitialStateError(ValueError):
    """Raised when a snapshot cannot serve as a complete planner initial state."""

    missing: tuple[str, ...]

    @property
    def code(self) -> str:
        return "INCOMPLETE_INITIAL_STATE"

    def __str__(self) -> str:
        fields = ", ".join(self.missing) if self.missing else "(none)"
        return f"{self.code}: missing required fields: {fields}"


def missing_fields(state: GameState | RawGameState) -> tuple[str, ...]:
    """Return the sorted, de-duplicated paths of missing required fields.

    Coverage (aligned with ADR-0002/0003):
    - snapshot identity/time: seq, game_time, tick;
    - players: non-empty; per player race, minerals, vespene, supply_used, supply_cap;
    - units and buildings collections exist (empty is allowed);
    - every unit: unit_ref, type_ref, owner, pos.x/pos.y, hp, hp_max;
    - every building: building_ref, type_ref, owner, resolved placement, hp, hp_max;
    - map_layers is present (the planner receives enriched snapshots only).
    """

    missing: list[str] = []

    if not isinstance(state.seq, int):
        missing.append("seq")
    if not isinstance(state.game_time, int | float):
        missing.append("game_time")
    if not isinstance(state.tick, int):
        missing.append("tick")

    if state.players is None:
        missing.append("players")
    else:
        if not state.players:
            missing.append("players")
        for player_id, player in state.players.items():
            prefix = f"players[{player_id}]"
            if not isinstance(player.race, str) or not player.race:
                missing.append(f"{prefix}.race")
            for field_name in ("minerals", "vespene", "supply_used", "supply_cap"):
                if not isinstance(getattr(player, field_name), int):
                    missing.append(f"{prefix}.{field_name}")

    if state.units is None:
        missing.append("units")
    else:
        for index, unit in enumerate(state.units):
            prefix = f"units[{index}]"
            if not isinstance(unit.unit_ref, str) or not unit.unit_ref:
                missing.append(f"{prefix}.unit_ref")
            if not isinstance(unit.type_ref, str) or not unit.type_ref:
                missing.append(f"{prefix}.type_ref")
            if not isinstance(unit.owner, int):
                missing.append(f"{prefix}.owner")
            if not isinstance(unit.pos.x, int | float) or not isinstance(unit.pos.y, int | float):
                missing.append(f"{prefix}.pos")
            if not isinstance(unit.hp, int | float):
                missing.append(f"{prefix}.hp")
            if not isinstance(unit.hp_max, int | float):
                missing.append(f"{prefix}.hp_max")

    if state.buildings is None:
        missing.append("buildings")
    else:
        for index, building in enumerate(state.buildings):
            prefix = f"buildings[{index}]"
            if not isinstance(building.building_ref, str) or not building.building_ref:
                missing.append(f"{prefix}.building_ref")
            if not isinstance(building.type_ref, str) or not building.type_ref:
                missing.append(f"{prefix}.type_ref")
            if not isinstance(building.owner, int):
                missing.append(f"{prefix}.owner")
            if not building.placement.resolved:
                missing.append(f"{prefix}.placement")
            if not isinstance(building.hp, int | float):
                missing.append(f"{prefix}.hp")
            if not isinstance(building.hp_max, int | float):
                missing.append(f"{prefix}.hp_max")

    if state.map_layers is None:
        missing.append("map_layers")

    return tuple(sorted(set(missing)))


def ensure_complete(
    state: GameState | RawGameState,
    *,
    consumer: str = "planner",
) -> None:
    """Raise ``INCOMPLETE_INITIAL_STATE`` naming every missing field."""
    missing = missing_fields(state)
    if missing:
        raise IncompleteInitialStateError(missing)
