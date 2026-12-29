"""Live spatial model: real map geometry -> MapModel -> SpatialIndex.

004 remediation, phase 1b.  The Flow atom layer consumes a "tactical" object with
three members (``group_center(units)``, ``regions``, ``region_center(region)``), which
is exactly :class:`tactical_map.SpatialIndex`.  What was missing in the live path was a
:class:`tactical_map.MapModel` built from the real map, so every region atom degraded to
"no data".

The region derivation itself is NOT reimplemented here: ``planning.regions_from_geometry``
already derives main base / natural / enemy natural / enemy base / ramp / mineral fields
/ chokepoints from start locations, geyser clusters, the height map and the pathing grid,
and the planning API already ships it to the browser.  This module only adapts that one
algorithm into the tactical_map types, so both consumers keep a single source of truth.

Layering note: the adapter lives in ``runtime`` (not ``tactical_map``) because
``tactical_map`` sits below ``planning`` in the ADR-0001 layer graph and must not import
it.  Moving the derivation down into ``tactical_map`` is a follow-up refactor, not a
behaviour change, so it is deliberately out of scope for the remediation.
"""

from __future__ import annotations

from typing import Any, cast

from game import GameState, GridPos, Point2
from planning import regions_from_geometry
from planning.models import PlanningState, PlanningUnit
from tactical_map import MapModel, Region, UnitFilter

from .scouting_map import search_points_from_geometry

__all__ = ["build_live_map_model", "cluster_payload", "region_center_or_none"]

_DEFAULT_MAP_SIZE = 256


def navigation_geometry(geometry: dict[str, Any]) -> dict[str, Any]:
    """Prefer the bounded native ground mask for connectivity, keeping planning layers unchanged."""
    rows = geometry.get("navigation_rows")
    size = geometry.get("map_size") or {}
    w, h = size.get("width"), size.get("height")
    if (
        isinstance(rows, list)
        and isinstance(w, int)
        and isinstance(h, int)
        and w > 0
        and h > 0
        and w * h <= 65536
        and len(rows) == h
        and all(isinstance(row, str) and len(row) == w and set(row) <= {"0", "1"} for row in rows)
    ):
        return {**geometry, "pathing_step": 1, "pathing": [[int(c) for c in row] for row in rows]}
    return geometry


def _planning_state(state: GameState | None) -> PlanningState | None:
    """Project the enriched snapshot onto the minimal shape the derivation needs."""
    if state is None:
        return None
    race = "terran"
    player = state.players.get(0) if state.players else None
    if player is not None:
        race = player.race
    return PlanningState(
        race=race,
        units=[PlanningUnit(type_ref=u.type_ref, x=u.pos.x, y=u.pos.y, owner=u.owner) for u in state.units],
    )


def build_live_map_model(
    geometry: dict[str, Any] | None,
    state: GameState | None = None,
    map_id: str = "live",
) -> MapModel | None:
    """Build a MapModel from captured SC2 geometry, or None when it is not derivable.

    Returns None (never a partially-fabricated model) when geometry is missing or holds
    fewer than two start locations, so callers degrade to "no spatial data" instead of
    aiming at invented coordinates.
    """
    if not geometry:
        return None
    raw_regions = regions_from_geometry(geometry, _planning_state(state))
    if not raw_regions:
        return None

    size = geometry.get("map_size") or {}
    width = int(size.get("width", _DEFAULT_MAP_SIZE) or _DEFAULT_MAP_SIZE)
    height = int(size.get("height", _DEFAULT_MAP_SIZE) or _DEFAULT_MAP_SIZE)

    regions: list[Region] = []
    seen: set[str] = set()
    for raw in raw_regions:
        region_id = str(raw.get("region_id", ""))
        if not region_id or region_id in seen:
            continue
        tl_raw = raw.get("tl") or {}
        br_raw = raw.get("br") or {}
        tl = GridPos(int(tl_raw.get("x", 0)), int(tl_raw.get("y", 0)))
        br = GridPos(int(br_raw.get("x", 0)), int(br_raw.get("y", 0)))
        # Drop anything the MapModel invariants would reject; a single bad rectangle must
        # not cost us the whole spatial model.
        if br.x < tl.x or br.y < tl.y:
            continue
        if tl.x < 0 or tl.y < 0 or br.x >= width or br.y >= height:
            continue
        center = raw.get("center") or {}
        anchor = None
        if "x" in center and "y" in center:
            anchor = Point2(float(center["x"]), float(center["y"]))
        regions.append(
            Region(
                region_id=region_id,
                tl=tl,
                br=br,
                display_name_zh=str(raw.get("display_name_zh", "")),
                anchor=anchor,
            )
        )
        seen.add(region_id)

    if not regions:
        return None
    nav = navigation_geometry(geometry)
    return MapModel(
        map_id=map_id,
        width=width,
        height=height,
        regions=tuple(regions),
        search_points=search_points_from_geometry(nav),
        resource_search_points=search_points_from_geometry(nav, resources_only=True),
        reachable_search_cells=search_points_from_geometry(nav, coverage_cells=True),
    )


def region_center_or_none(tactical: Any, region: str) -> Point2 | None:
    """``region_center`` that answers None for an unknown region id."""
    if tactical is None:
        return None
    try:
        return cast("Point2 | None", tactical.region_center(region))
    except KeyError:
        return None


def cluster_payload(tactical: Any, catalog: Any, radius: float) -> dict[str, list[dict[str, float]]]:
    """Where units are massing, per side, for the cockpit's cluster overlay.

    Workers are excluded on purpose: a permanent cluster on our own mineral line is not
    news and would outweigh the fight that is.  Owner keeps our army and theirs separate
    (UnitFilter used to have no instance-level dimension, which merged both sides).
    """
    if tactical is None:
        return {}
    workers = tuple(entry.id for entry in catalog.units.where(role="worker"))
    whole_map = Point2(0.0, 0.0)
    clusters: dict[str, list[dict[str, float]]] = {}
    for side, owner in (("own", 0), ("enemy", 1)):
        centers = tactical.cluster_centers(
            whole_map,
            UnitFilter(owner=owner, exclude_types=workers),
            radius=radius,
        )
        clusters[side] = [{"x": float(center.x), "y": float(center.y)} for center in centers]
    return clusters
