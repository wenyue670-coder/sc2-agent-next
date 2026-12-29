"""Catalog JSON loading and validation.

Loading rules (ADR-0002 §2): schema + version checked on load; missing fields are an
error, never a silent default; data files are the single source of truth.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .registry import CatalogEntry, CatalogLoadError, LayerProvided

_SCHEMA_PATH = Path(__file__).with_name("catalog.schema.json")


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(_SCHEMA_PATH.read_text(encoding="utf-8"))
    return Draft202012Validator(schema)


def validate_catalog_dict(data: Mapping[str, Any]) -> None:
    errors = sorted(_validator().iter_errors(dict(data)), key=lambda e: list(e.path))
    if errors:
        paths = [".".join(str(part) for part in e.path) or "<root>" for e in errors[:10]]
        raise CatalogLoadError(
            "catalog failed schema validation: "
            + "; ".join(f"{path}: {e.message}" for path, e in zip(paths, errors, strict=False))
        )


def _require(data: Mapping[str, Any], key: str, *, where: str) -> Any:
    value = data.get(key)
    if value is None:
        raise CatalogLoadError(f"{where}: missing required field {key!r}")
    return value


def _entry_from_dict(data: Mapping[str, Any], race: str) -> CatalogEntry:
    where = f"catalog {race} entry {data.get('id', '<missing id>')!r}"
    type_id = _require(data, "id", where=where)
    if not type_id.startswith(f"{race}/"):
        raise CatalogLoadError(f"{where}: id must start with {race}/")
    costs = _require(data, "costs", where=where)

    layers_provided_raw = data.get("layers_provided", ())
    layers_provided = []
    for item in layers_provided_raw:
        if isinstance(item, str):
            layers_provided.append(LayerProvided(layer_id=item))
        else:
            layers_provided.append(LayerProvided(layer_id=item["layer_id"], radius=item.get("radius")))
    layers_required = tuple(data.get("layers_required", ()))

    return CatalogEntry(
        id=type_id,
        race=race,
        kind=_require(data, "kind", where=where),
        sc2_name=_require(data, "sc2_name", where=where),
        display_name_zh=_require(data, "display_name_zh", where=where),
        description_zh=_require(data, "description_zh", where=where),
        aliases_zh=tuple(_require(data, "aliases_zh", where=where)),
        roles=tuple(_require(data, "roles", where=where)),
        capabilities=tuple(_require(data, "capabilities", where=where)),
        tags=tuple(_require(data, "tags", where=where)),
        costs={"minerals": float(costs["minerals"]), "vespene": float(costs["vespene"])},
        supply_cost=data.get("supply_cost"),
        build_time=data.get("build_time"),
        produced_by=tuple(data.get("produced_by", ())),
        requires=tuple(data.get("requires", ())),
        requires_addon=data.get("requires_addon"),
        production_ability=data.get("production_ability"),
        footprint_size=data.get("footprint_size"),
        place_on_geyser=bool(data.get("place_on_geyser", False)),
        requires_power=bool(data.get("requires_power", False)),
        is_addon=bool(data.get("is_addon", False)),
        addon_of=data.get("addon_of"),
        morphs_from=data.get("morphs_from"),
        supply_provided=int(data.get("supply_provided", 0)),
        researched_from=tuple(data.get("researched_from", ())),
        requires_techlab=bool(data.get("requires_techlab", False)),
        research_ability=data.get("research_ability"),
        layers_provided=tuple(layers_provided),
        layers_required=layers_required,
    )


def entries_from_dict(data: Mapping[str, Any]) -> dict[str, tuple[CatalogEntry, ...]]:
    """Validate one race dict and return entries grouped by units/buildings/upgrades."""
    validate_catalog_dict(data)
    race = data["race"]
    return {
        "units": tuple(_entry_from_dict(item, race) for item in data["units"]),
        "buildings": tuple(_entry_from_dict(item, race) for item in data["buildings"]),
        "upgrades": tuple(_entry_from_dict(item, race) for item in data["upgrades"]),
    }


def load_catalog_dict(source: str | Path | Mapping[str, Any]) -> dict[str, Any]:
    """Load + validate a catalog from a path or an already-parsed mapping.

    Returns the grouping ``{"race": ..., "units": [...], ...}`` where the entries are
    :class:`CatalogEntry` instances.
    """
    if isinstance(source, Mapping):
        data = dict(source)
        entries = entries_from_dict(data)
        return {
            "race": data["race"],
            "units": list(entries["units"]),
            "buildings": list(entries["buildings"]),
            "upgrades": list(entries["upgrades"]),
        }
    path = Path(source)
    if not path.is_file():
        raise CatalogLoadError(f"catalog file not found: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CatalogLoadError(f"catalog {path} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise CatalogLoadError(f"catalog {path} must be a JSON object")
    entries = entries_from_dict(raw)
    return {
        "race": raw["race"],
        "units": list(entries["units"]),
        "buildings": list(entries["buildings"]),
        "upgrades": list(entries["upgrades"]),
    }
