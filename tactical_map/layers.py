"""Map-layer query helpers (ADR-0001 §5: tactical_map only queries layers)."""

from __future__ import annotations

from game import GameState, GridPos, MapLayer, MapLayerValue


def get_layer(
    state: GameState,
    layer_id: str,
    pos: GridPos,
    default: MapLayerValue = None,
) -> MapLayerValue:
    """Read one cell of one map layer; never computes or mutates layer semantics."""
    layer: MapLayer | None = state.map_layers.get(layer_id)
    if layer is None:
        return default
    return layer.get(pos)


def layer_ids(state: GameState) -> tuple[str, ...]:
    return tuple(sorted(state.map_layers))
