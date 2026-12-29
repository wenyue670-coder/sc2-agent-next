"""GameState model.

Authoritative docs:
- ADR-0002 §3: generic state model, no race-specific fixed fields.
- ADR-0009: everything carries seq / game_time; stale data is never a current fact.
- ADR-0026 §5: driver emits RawGameState with dynamic raw layers; runtime.world (or an
  offline importer) enriches the deterministic layers before core consumers see a
  GameState.

The two snapshot types are deliberately separate dataclasses (M1-5): ``RawGameState``
is what the driver produces, ``GameState`` is the enriched snapshot handed to
tactical_map / constraint / planner / flow / agent / browser.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .combat import CombatProfile
from .coordinates import GridPos, Placement, Point2

MapLayerValue = bool | int | float | None


def _immutable_mapping[K, V](value: Mapping[K, V] | None) -> Mapping[K, V]:
    if value is None:
        return MappingProxyType({})
    return MappingProxyType(dict(value))


def _optional_mapping[K, V](value: Mapping[K, V] | None) -> Mapping[K, V] | None:
    """Preserve ``None`` so the completeness checklist can name the missing field."""
    return None if value is None else MappingProxyType(dict(value))


@dataclass(frozen=True, slots=True)
class PlayerState:
    """Per-player snapshot fields. No race-specific fixed fields (ADR-0002 §3)."""

    player_id: int
    race: str
    minerals: int
    vespene: int
    supply_used: int
    supply_cap: int
    # Cumulative amounts harvested so far, straight from SC2's score data. The current
    # "minerals" field mixes income with spending, so it cannot answer "how fast are we
    # actually mining"; these can, and they let a projection be compared against what the
    # game really did (ADR-0036 lists the harvest rate as an unmeasured gap).
    collected_minerals: int = 0
    collected_vespene: int = 0

    def __post_init__(self) -> None:
        if self.race not in {"terran", "protoss", "zerg"}:
            raise ValueError(f"unknown race: {self.race!r}")


@dataclass(frozen=True, slots=True)
class UnitInstance:
    """Instance data only; type attributes live in the catalog (ADR-0002 §3)."""

    unit_ref: str
    type_ref: str
    owner: int
    pos: Point2
    hp: float
    hp_max: float
    progress: float = 1.0
    production: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    flags: frozenset[str] = frozenset()
    orders: tuple[dict[str, Any], ...] = ()
    combat: CombatProfile | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "production", _immutable_mapping(self.production))
        object.__setattr__(self, "flags", frozenset(self.flags))
        object.__setattr__(self, "orders", tuple(self.orders))
        if self.hp_max <= 0:
            raise ValueError("hp_max must be > 0")

    @property
    def hp_ratio(self) -> float:
        return max(0.0, min(1.0, self.hp / self.hp_max))


@dataclass(frozen=True, slots=True)
class BuildingInstance:
    """Building instance; placement is always tl + br + size (ADR-0027 §2)."""

    building_ref: str
    type_ref: str
    owner: int
    placement: Placement
    hp: float
    hp_max: float
    progress: float = 1.0
    production: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    flags: frozenset[str] = frozenset()
    # How many workers are actually inside this structure, and how many it wants. SC2
    # reports both for resource structures (refinery / extractor / assimilator) and for
    # town halls. Without them, "are the workers really on gas?" cannot be answered from a
    # snapshot - which is exactly what blocked the vespene measurement in ADR-0036.
    # -1 means the driver had nothing to report for this structure.
    assigned_harvesters: int = -1
    ideal_harvesters: int = -1
    combat: CombatProfile | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "production", _immutable_mapping(self.production))
        object.__setattr__(self, "flags", frozenset(self.flags))
        if self.hp_max <= 0:
            raise ValueError("hp_max must be > 0")

    @property
    def hp_ratio(self) -> float:
        return max(0.0, min(1.0, self.hp / self.hp_max))


@dataclass(frozen=True, slots=True)
class MapLayer:
    """One two-dimensional map attribute layer (creep / power / visibility / ...).

    Grid-space layer with bottom-left origin. ``get`` returns the explicit cell value,
    falling back to ``default`` outside bounds so consumers never guess game meaning.
    """

    layer_id: str
    width: int
    height: int
    cells: tuple[tuple[MapLayerValue, ...], ...] = ()
    default: MapLayerValue = None

    def __post_init__(self) -> None:
        if self.width < 0 or self.height < 0:
            raise ValueError("layer dimensions must be >= 0")
        rows = tuple(tuple(row) for row in self.cells)
        # An empty ``cells`` means "every cell is ``default``"; this is the sparse
        # form used by fixture layers and by drivers that only fill part of a map.
        if len(rows) != 0 and len(rows) != self.height:
            raise ValueError(f"layer {self.layer_id!r}: {len(rows)} rows != height {self.height}")
        for y, row in enumerate(rows):
            if len(row) != self.width:
                raise ValueError(f"layer {self.layer_id!r}: row {y} has {len(row)} cells != width {self.width}")
        object.__setattr__(self, "cells", rows)

    def get(self, pos: GridPos) -> MapLayerValue:
        if 0 <= pos.x < self.width and 0 <= pos.y < self.height and self.cells:
            return self.cells[pos.y][pos.x]
        return self.default


@dataclass(frozen=True, slots=True)
class RawGameState:
    """Driver-produced snapshot: dynamic raw layers only, deterministic layers absent."""

    seq: int
    game_time: float
    tick: int
    players: Mapping[int, PlayerState]
    units: tuple[UnitInstance, ...]
    buildings: tuple[BuildingInstance, ...]
    map_layers: Mapping[str, MapLayer]
    upgrades: tuple[str, ...] = ()
    hazards: tuple[tuple[str, Point2, float], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "players", _optional_mapping(self.players))
        object.__setattr__(
            self,
            "units",
            None if self.units is None else tuple(self.units),
        )
        object.__setattr__(
            self,
            "buildings",
            None if self.buildings is None else tuple(self.buildings),
        )
        object.__setattr__(self, "map_layers", _optional_mapping(self.map_layers))
        object.__setattr__(self, "upgrades", tuple(self.upgrades))
        object.__setattr__(self, "hazards", tuple(self.hazards))
        if isinstance(self.seq, int) and self.seq < 0:
            raise ValueError("seq must be >= 0")

    @property
    def source(self) -> str:
        return "raw"


@dataclass(frozen=True, slots=True)
class GameState:
    """Enriched snapshot for core consumers. Only this type crosses the runtime edge."""

    seq: int
    game_time: float
    tick: int
    players: Mapping[int, PlayerState]
    units: tuple[UnitInstance, ...]
    buildings: tuple[BuildingInstance, ...]
    map_layers: Mapping[str, MapLayer]
    upgrades: tuple[str, ...] = ()
    hazards: tuple[tuple[str, Point2, float], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "players", _optional_mapping(self.players))
        object.__setattr__(
            self,
            "units",
            None if self.units is None else tuple(self.units),
        )
        object.__setattr__(
            self,
            "buildings",
            None if self.buildings is None else tuple(self.buildings),
        )
        object.__setattr__(self, "map_layers", _optional_mapping(self.map_layers))
        object.__setattr__(self, "upgrades", tuple(self.upgrades))
        object.__setattr__(self, "hazards", tuple(self.hazards))
        if isinstance(self.seq, int) and self.seq < 0:
            raise ValueError("seq must be >= 0")

    @property
    def source(self) -> str:
        return "enriched"

    @classmethod
    def from_raw(
        cls,
        raw: RawGameState,
        *,
        map_layers: Mapping[str, MapLayer] | None = None,
    ) -> GameState:
        """Re-type an enriched snapshot; layer completion itself belongs to runtime.world
        or an offline importer (ADR-0026 §5)."""
        return cls(
            seq=raw.seq,
            game_time=raw.game_time,
            tick=raw.tick,
            players=raw.players,
            units=raw.units,
            buildings=raw.buildings,
            map_layers=raw.map_layers if map_layers is None else map_layers,
            upgrades=raw.upgrades,
            hazards=raw.hazards,
        )

    def unit_counts(self) -> dict[str, int]:
        """Count units by stable type ID; purely a read convenience."""
        counts: dict[str, int] = {}
        for unit in self.units:
            counts[unit.type_ref] = counts.get(unit.type_ref, 0) + 1
        return counts
