"""Region and map model for tactical_map.

Authoritative docs:
- ADR-0008 §2-3: L0/L1 map layers, integer-grid regions, V1 fixture maps.
- ADR-0027 §4: regions use integer min-corner + max-corner rectangles.

A region rectangle covers grid cells ``[tl.x, br.x] x [tl.y, br.y]``, i.e. the
continuous world rectangle ``[tl.x, br.x + 1) x [tl.y, br.y + 1)``. Unless a
region declares an explicit ``anchor``, its center is the center of that world
rectangle — the same convention SC2 uses for ``playable_area.center``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from game import GridPos, Point2


@dataclass(frozen=True, slots=True)
class Region:
    """Integer-grid rectangular region with an optional explicit anchor."""

    region_id: str
    tl: GridPos
    br: GridPos
    display_name_zh: str = ""
    anchor: Point2 | None = None

    def __post_init__(self) -> None:
        if self.br.x < self.tl.x or self.br.y < self.tl.y:
            raise ValueError(f"region {self.region_id!r}: br must be >= tl")

    @property
    def width(self) -> int:
        return self.br.x - self.tl.x + 1

    @property
    def height(self) -> int:
        return self.br.y - self.tl.y + 1

    @property
    def center(self) -> Point2:
        """Anchor if declared, otherwise the world-rectangle center (ADR-0011)."""
        if self.anchor is not None:
            return self.anchor
        return Point2(
            (self.tl.x + self.br.x + 1) / 2.0,
            (self.tl.y + self.br.y + 1) / 2.0,
        )

    def contains_grid(self, pos: GridPos) -> bool:
        return self.tl.x <= pos.x <= self.br.x and self.tl.y <= pos.y <= self.br.y

    def contains_point(self, pos: Point2) -> bool:
        return self.tl.x <= pos.x < self.br.x + 1 and self.tl.y <= pos.y < self.br.y + 1


@dataclass(frozen=True, slots=True)
class MapModel:
    """L0/L1 fixture map: dimensions + named regions (ADR-0008 §2)."""

    map_id: str
    width: int
    height: int
    regions: tuple[Region, ...] = ()
    search_points: tuple[Point2, ...] = ()
    resource_search_points: tuple[Point2, ...] = ()
    reachable_search_cells: tuple[Point2, ...] = ()
    _by_id: dict[str, Region] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_id: dict[str, Region] = {}
        for region in self.regions:
            if region.region_id in by_id:
                raise ValueError(f"duplicate region id: {region.region_id!r}")
            by_id[region.region_id] = region
            if region.tl.x < 0 or region.tl.y < 0 or region.br.x >= self.width or region.br.y >= self.height:
                raise ValueError(f"region {region.region_id!r} out of map bounds {self.width}x{self.height}")
        object.__setattr__(self, "_by_id", by_id)

    def region(self, region_id: str) -> Region:
        return self._by_id[region_id]

    @property
    def regions_by_id(self) -> Mapping[str, Region]:
        """Read-only ``region_id -> Region`` view (consumers that need lookup by id)."""
        return MappingProxyType(self._by_id)

    def region_at(self, pos: GridPos) -> Region | None:
        for region in self.regions:
            if region.contains_grid(pos):
                return region
        return None

    def region_containing(self, pos: Point2) -> Region | None:
        for region in self.regions:
            if region.contains_point(pos):
                return region
        return None
