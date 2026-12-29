"""Catalog package: JSON data files + schema + read-only registries (ADR-0002)."""

from .loader import CatalogLoadError, load_catalog_dict, validate_catalog_dict
from .registry import CatalogEntry, GameCatalog, LayerProvided, TypeRegistry

__all__ = [
    "CatalogEntry",
    "CatalogLoadError",
    "GameCatalog",
    "LayerProvided",
    "TypeRegistry",
    "load_catalog_dict",
    "validate_catalog_dict",
]
