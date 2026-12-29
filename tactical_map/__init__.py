"""Spatial queries: coordinates, regions, footprints, map layers. No game rules or economic simulation."""

from .layers import get_layer, layer_ids
from .regions import MapModel, Region
from .spatial import SpatialIndex, UnitFilter

__all__ = [
    "MapModel",
    "Region",
    "SpatialIndex",
    "UnitFilter",
    "get_layer",
    "layer_ids",
]
