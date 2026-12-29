"""Read-only type registry and GameCatalog.

Authoritative doc: ADR-0002 §2. Downstream code queries by role / capability / tags /
kind, never by concrete type names, and never branches on ``sc2_name``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

# Registry entry kinds, mirrored in catalog.schema.json.
KIND_WORKER = "worker"
KIND_ARMY = "army"
KIND_STRUCTURE = "structure"
KIND_ADDON = "addon"
KIND_UPGRADE = "upgrade"


class CatalogLoadError(ValueError):
    """Raised for schema violations, missing files, or cross-file ID problems."""


@dataclass(frozen=True, slots=True)
class LayerProvided:
    """A layer this type provides (e.g. protoss/pylon provides ``power``)."""

    layer_id: str
    radius: float | None = None


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """One immutable catalog row.

    Query fields come from the JSON data file; runtime semantics only ever use
    ``id`` and these data fields, never the ``sc2_name`` driver mapping.
    """

    id: str
    race: str
    kind: str
    sc2_name: str
    display_name_zh: str
    description_zh: str
    aliases_zh: tuple[str, ...]
    roles: tuple[str, ...]
    capabilities: tuple[str, ...]
    tags: tuple[str, ...]
    costs: Mapping[str, float]
    supply_cost: int | None = None
    build_time: float | None = None
    produced_by: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    requires_addon: str | None = None
    production_ability: str | None = None
    footprint_size: int | None = None
    place_on_geyser: bool = False
    requires_power: bool = False
    is_addon: bool = False
    addon_of: str | None = None
    morphs_from: str | None = None
    supply_provided: int = 0
    researched_from: tuple[str, ...] = ()
    requires_techlab: bool = False
    research_ability: str | None = None
    layers_provided: tuple[LayerProvided, ...] = ()
    layers_required: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "aliases_zh", tuple(self.aliases_zh))
        object.__setattr__(self, "roles", tuple(self.roles))
        object.__setattr__(self, "capabilities", tuple(self.capabilities))
        object.__setattr__(self, "tags", tuple(self.tags))
        object.__setattr__(self, "produced_by", tuple(self.produced_by))
        object.__setattr__(self, "requires", tuple(self.requires))
        object.__setattr__(self, "researched_from", tuple(self.researched_from))
        object.__setattr__(self, "layers_provided", tuple(self.layers_provided))
        object.__setattr__(self, "layers_required", tuple(self.layers_required))
        object.__setattr__(self, "costs", MappingProxyType(dict(self.costs)))

    def matches(self, **criteria: Any) -> bool:
        for key, value in criteria.items():
            if value is None:
                if getattr(self, key, None) is not None:
                    return False
            elif key in {"roles", "capabilities", "tags", "produced_by", "requires"}:
                if value not in getattr(self, key, ()):
                    return False
            elif key in {"aliases_zh"}:
                if value not in self.aliases_zh:
                    return False
            elif key in {"researched_from"}:
                if value not in self.researched_from:
                    return False
            elif key == "role":
                if value not in self.roles:
                    return False
            elif key == "capability":
                if value not in self.capabilities:
                    return False
            elif key == "tag":
                if value not in self.tags:
                    return False
            else:
                if getattr(self, key, None) != value:
                    return False
        return True


class TypeRegistry:
    """Immutable, query-only registry over one entry kind (units/buildings/upgrades)."""

    def __init__(self, entries: Iterable[CatalogEntry]) -> None:
        self._entries: tuple[CatalogEntry, ...] = tuple(entries)
        self._by_id: Mapping[str, CatalogEntry] = MappingProxyType({entry.id: entry for entry in self._entries})
        if len(self._by_id) != len(self._entries):
            raise CatalogLoadError("duplicate type id inside one race file")

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[CatalogEntry]:
        return iter(self._entries)

    def __contains__(self, type_id: object) -> bool:
        return type_id in self._by_id

    def get(self, type_id: str) -> CatalogEntry | None:
        return self._by_id.get(type_id)

    def __getitem__(self, type_id: str) -> CatalogEntry:
        entry = self._by_id.get(type_id)
        if entry is None:
            raise KeyError(f"unknown type id: {type_id!r}")
        return entry

    def where(self, **criteria: Any) -> tuple[CatalogEntry, ...]:
        """Filter by equality or membership, e.g. ``where(role="worker")``,
        ``where(capability="gather_gas")``, ``where(kind="army")``."""
        return tuple(entry for entry in self._entries if entry.matches(**criteria))

    def ids(self) -> tuple[str, ...]:
        return tuple(entry.id for entry in self._entries)


@dataclass(frozen=True, slots=True)
class GameCatalog:
    """Loaded, read-only three-race catalog.

    Use :meth:`load` for one race or :meth:`load_all` for the bundled data files.
    The bundled JSON files are the single source of truth; code never maintains a
    second data table (ADR-0002 §2).
    """

    units: TypeRegistry = field(compare=False)
    buildings: TypeRegistry = field(compare=False)
    upgrades: TypeRegistry = field(compare=False)
    races: frozenset[str] = frozenset()
    source_paths: tuple[Path, ...] = ()

    @classmethod
    def load_all(cls) -> GameCatalog:
        # Local import avoids a loader -> registry -> loader cycle.
        from .loader import load_catalog_dict

        catalog_dir = Path(__file__).resolve().parent
        entries_by_kind: dict[str, list[CatalogEntry]] = {
            "units": [],
            "buildings": [],
            "upgrades": [],
        }
        races: set[str] = set()
        paths: list[Path] = []
        for race in ("terran", "protoss", "zerg"):
            path = catalog_dir / f"{race}.json"
            entries = load_catalog_dict(path)
            races.add(entries["race"])
            for kind in ("units", "buildings", "upgrades"):
                entries_by_kind[kind].extend(entries[kind])
            paths.append(path)
        return cls(
            units=TypeRegistry(entries_by_kind["units"]),
            buildings=TypeRegistry(entries_by_kind["buildings"]),
            upgrades=TypeRegistry(entries_by_kind["upgrades"]),
            races=frozenset(races),
            source_paths=tuple(paths),
        )

    @classmethod
    def load(cls, path: str | Path) -> GameCatalog:
        """Load one race file into a standalone catalog (used by M1 tests)."""
        # Local import avoids a loader -> registry -> loader cycle.
        from .loader import load_catalog_dict

        entries = load_catalog_dict(Path(path))
        return cls(
            units=TypeRegistry(entries["units"]),
            buildings=TypeRegistry(entries["buildings"]),
            upgrades=TypeRegistry(entries["upgrades"]),
            races=frozenset({entries["race"]}),
            source_paths=(Path(path),),
        )

    def unit(self, type_id: str) -> CatalogEntry:
        return self.units[type_id]

    def building(self, type_id: str) -> CatalogEntry:
        return self.buildings[type_id]

    def upgrade(self, type_id: str) -> CatalogEntry:
        return self.upgrades[type_id]

    def resolve(self, type_id: str) -> CatalogEntry:
        """Resolve a stable ID across all three registries."""
        for registry in (self.units, self.buildings, self.upgrades):
            entry = registry.get(type_id)
            if entry is not None:
                return entry
        raise KeyError(f"unknown type id: {type_id!r}")
