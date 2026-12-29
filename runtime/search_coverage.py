"""Choose actual never-revealed passable patches, not presumed cleared waypoints."""

from collections.abc import Sequence
from math import floor, isfinite, sqrt
from typing import Any

from game import GameState, GridPos, Point2


def unseen_patches(
    world: GameState, tactical: Any, center: Point2, deferred: Sequence[dict[str, Any]]
) -> tuple[Point2 | None, Point2 | None, dict[str, int]]:
    visibility = world.map_layers.get("visibility")
    cells = getattr(tactical, "reachable_search_cells", ())
    if visibility is None or not cells:
        return None, None, {}
    buckets: dict[tuple[int, int], list[Point2]] = {}
    total = unseen = 0
    for point in cells[:65536]:
        if not isinstance(point, Point2) or not all(isfinite(v) for v in point):
            continue
        if not (0 <= point.x < visibility.width and 0 <= point.y < visibility.height):
            continue
        total += 1
        if visibility.get(GridPos(floor(point.x), floor(point.y))) != 0:
            continue
        unseen += 1
        buckets.setdefault((floor(point.x / 8), floor(point.y / 8)), []).append(point)
    candidates = []
    for points in buckets.values():
        mean = Point2(sum(p.x for p in points) / len(points), sum(p.y for p in points) / len(points))
        point = min(points, key=lambda p: (p.distance(mean), p.x, p.y))
        if any(point.distance(Point2(*r["point"])) <= 6 for r in deferred):
            continue
        candidates.append((point, len(points)))
    candidates.sort(key=lambda item: (center.distance(item[0]) / sqrt(item[1]), item[0].x, item[0].y))
    nearby = next((p for p, count in candidates if count >= 3 and center.distance(p) <= 24), None)
    return (
        nearby,
        candidates[0][0] if candidates else None,
        {
            "coverage_cells": total,
            "coverage_unseen": unseen,
            "coverage_deferred_patches": len(buckets) - len(candidates),
        },
    )
