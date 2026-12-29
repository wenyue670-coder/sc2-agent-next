"""Spatial tools and seq-cached spatial index.

Authoritative docs:
- spec-003 §4.4: region_center / group_center / distance / nearest_units /
  cluster_centers are read-only, cached per GameState seq, invalidated on new seq.
- ADR-0011 §3: these tools are provided by tactical_map; modules never compute
  distance or centers themselves.
- Empty-group semantics (spec-003 §3.2 / M3-3): group_center returns None; callers
  turn that into "false" for center-dependent predicates.

Fixed algorithm choices (locked by tests, per spec-003 §4.4):
- group_center: arithmetic mean of member positions (centroid);
- cluster_centers: greedy clustering over unit_ref-ascending units, cluster radius
  5.0 world units by default, cluster center = centroid of members.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from game import GameCatalog, GameState, Point2, UnitInstance
from game.catalog import CatalogEntry

from .regions import MapModel, Region


@dataclass(frozen=True, slots=True)
class UnitFilter:
    """Selector filters for spatial queries (spec-003 §4.3).

    Two dimensions, applied in different places on purpose: every field except owner is
    a property of the TYPE and is answered by matches() from the catalog entry, while
    owner is a property of the INSTANCE and is applied against the unit itself.

    Without that split a cluster query cannot separate our army from theirs, and an
    overlay that merges both into one blob is worse than no overlay at all.
    """

    type_in: tuple[str, ...] = ()
    exclude_types: tuple[str, ...] = ()
    capability: str | None = None
    role: str | None = None
    tags: tuple[str, ...] = ()
    # None means either side; 0 is ours, anything else is theirs (see GameState).
    owner: int | None = None

    def matches(self, entry: CatalogEntry) -> bool:
        """Type-level match only; instance-level owner is checked in _matching_units."""
        if self.type_in and entry.id not in self.type_in:
            return False
        if entry.id in self.exclude_types:
            return False
        if self.capability is not None and self.capability not in entry.capabilities:
            return False
        if self.role is not None and self.role not in entry.roles:
            return False
        return not self.tags or all(tag in entry.tags for tag in self.tags)


def _centroid(points: Sequence[Point2]) -> Point2:
    n = len(points)
    return Point2(
        sum(p.x for p in points) / n,
        sum(p.y for p in points) / n,
    )


class SpatialIndex:
    """Seq-cached spatial queries over one GameState and one MapModel.

    Re-binding a GameState with a different ``seq`` clears the cache (ADR-0011 §3,
    M3-4). All returned values are immutable tuples / dataclasses, so repeated
    queries in the same seq are safe to share.
    """

    def __init__(
        self,
        state: GameState,
        map_model: MapModel,
        catalog: GameCatalog,
    ) -> None:
        self._state = state
        self._map_model = map_model
        self._catalog = catalog
        self._cache: dict[tuple, object] = {}

    @property
    def seq(self) -> int:
        return self._state.seq

    @property
    def search_points(self) -> tuple[Point2, ...]:
        """Finite static search sites; no enemy visibility or path guarantee."""
        return self._map_model.search_points

    @property
    def resource_search_points(self) -> tuple[Point2, ...]:
        return self._map_model.resource_search_points

    @property
    def reachable_search_cells(self) -> tuple[Point2, ...]:
        return self._map_model.reachable_search_cells

    @property
    def regions(self) -> Mapping[str, Region]:
        """``region_id -> Region`` for the bound map model.

        Region-scoped predicates (``group_center_in_region`` / ``enemy_visible_in`` /
        ``has_building(region=...)``) need the rectangle, not just the center, so the
        spatial model must expose lookup by id alongside ``region_center``.
        """
        return self._map_model.regions_by_id

    def rebind(self, state: GameState) -> None:
        if state.seq != self._state.seq:
            self._cache.clear()
        self._state = state

    def _cached(self, key: tuple, factory):
        if key in self._cache:
            return self._cache[key]
        result = factory()
        self._cache[key] = result
        return result

    # ---- spatial tools ---------------------------------------------------

    def region_center(self, region: str | Region) -> Point2:
        region_id = region.region_id if isinstance(region, Region) else region
        key = ("region_center", region_id)
        return self._cached(key, lambda: self._map_model.region(region_id).center)

    def group_center(self, units: Iterable[UnitInstance]) -> Point2 | None:
        """Centroid of unit positions; None for an empty group (M3-3)."""
        ordered = tuple(sorted(units, key=lambda u: u.unit_ref))
        key = ("group_center", tuple(u.unit_ref for u in ordered))
        return self._cached(
            key,
            lambda: _centroid(tuple(u.pos for u in ordered)) if ordered else None,
        )

    def distance(self, a: Point2 | None, b: Point2 | None) -> float | None:
        """World distance; None when either side is missing (empty group)."""
        if a is None or b is None:
            return None
        key = ("distance", (a.x, a.y), (b.x, b.y))
        return self._cached(key, lambda: a.distance(b))

    def distance_between(self, a: Point2 | None, b: Point2 | None) -> float | None:
        return self.distance(a, b)

    def nearest_units(
        self,
        target: Point2,
        filters: UnitFilter,
        k: int,
    ) -> tuple[str, ...]:
        """Nearest matching unit_refs: distance ascending, then unit_ref ascending."""
        if k <= 0:
            return ()
        candidates = self._matching_units(filters)
        ranked = sorted(
            candidates,
            key=lambda u: (u.pos.distance(target), u.unit_ref),
        )
        key = ("nearest_units", (target.x, target.y), filters, k)
        return self._cached(key, lambda: tuple(u.unit_ref for u in ranked[:k]))

    def cluster_centers(
        self,
        scope: str | Region | Point2,
        filters: UnitFilter,
        radius: float | None = None,
    ) -> tuple[Point2, ...]:
        """Deterministic greedy clusters; centers are member centroids.

        ``scope`` narrows candidates to a region, or to the whole map when given a
        Point2 (a point scope is a geographic anchor, not a radius filter). ``radius``
        is the merge distance between a unit and an existing cluster center
        (default 5.0 world units).
        """
        merge_radius = 5.0 if radius is None else radius
        candidates = [unit for unit in self._matching_units(filters) if self._in_scope(unit, scope)]
        candidates.sort(key=lambda u: u.unit_ref)

        clusters: list[list[UnitInstance]] = []
        for unit in candidates:
            for cluster in clusters:
                center = _centroid(tuple(m.pos for m in cluster))
                if unit.pos.distance(center) <= merge_radius:
                    cluster.append(unit)
                    break
            else:
                clusters.append([unit])

        scope_key = (
            ("region", scope.region_id)
            if isinstance(scope, Region)
            else ("point", (scope.x, scope.y))
            if isinstance(scope, Point2)
            else ("region", scope)
        )
        key = ("cluster_centers", scope_key, filters, radius)
        return self._cached(
            key,
            lambda: tuple(_centroid(tuple(u.pos for u in c)) for c in clusters),
        )

    # ---- helpers ---------------------------------------------------------

    def _matching_units(self, filters: UnitFilter) -> list[UnitInstance]:
        entries: dict[str, CatalogEntry] = {}
        for unit in self._state.units:
            entry = self._catalog.units.get(unit.type_ref)
            if entry is not None and filters.matches(entry):
                entries[unit.unit_ref] = entry
        return [
            unit
            for unit in self._state.units
            if unit.unit_ref in entries
            and unit.type_ref == entries[unit.unit_ref].id
            and (filters.owner is None or unit.owner == filters.owner)
        ]

    def _in_scope(
        self,
        unit: UnitInstance,
        scope: str | Region | Point2,
    ) -> bool:
        if isinstance(scope, Region):
            return scope.contains_point(unit.pos)
        if isinstance(scope, Point2):
            return True
        return self._map_model.region(scope).contains_point(unit.pos)
