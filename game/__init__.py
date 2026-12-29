"""Data directory, type registries, GameState, events, coordinates. No SC2 dependency."""

from .catalog import CatalogEntry, CatalogLoadError, GameCatalog, TypeRegistry
from .completeness import (
    IncompleteInitialStateError,
    ensure_complete,
    missing_fields,
)
from .coordinates import GridPos, Placement, Point2
from .events import (
    INTENT_KIND_ATTACK,
    INTENT_KIND_BUILD,
    INTENT_KIND_GATHER,
    INTENT_KIND_MOVE,
    INTENT_KIND_TRAIN,
    ApplyResult,
    GameEvent,
    Intent,
    SessionEvent,
)
from .ports import GamePort
from .state import (
    BuildingInstance,
    GameState,
    MapLayer,
    MapLayerValue,
    PlayerState,
    RawGameState,
    UnitInstance,
)

__all__ = [
    "ApplyResult",
    "BuildingInstance",
    "CatalogEntry",
    "CatalogLoadError",
    "GameCatalog",
    "GameEvent",
    "GamePort",
    "GameState",
    "GridPos",
    "INTENT_KIND_ATTACK",
    "INTENT_KIND_BUILD",
    "INTENT_KIND_GATHER",
    "INTENT_KIND_MOVE",
    "INTENT_KIND_TRAIN",
    "IncompleteInitialStateError",
    "Intent",
    "MapLayer",
    "MapLayerValue",
    "Placement",
    "PlayerState",
    "Point2",
    "RawGameState",
    "SessionEvent",
    "TypeRegistry",
    "UnitInstance",
    "ensure_complete",
    "missing_fields",
]
