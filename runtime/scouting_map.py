"""Finite search sites from captured static passability and neutral resources.

This sampled component is a conservative search aid, not a dynamic path or safety
guarantee. It contains no enemy coordinates and performs no native queries.
"""

from collections import deque
from math import ceil, isfinite
from typing import Any, TypeGuard

from game import Point2


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def search_points_from_geometry(
    geometry: dict[str, Any], *, resources_only: bool = False, coverage_cells: bool = False
) -> tuple[Point2, ...]:
    grid = geometry.get("pathing")
    step = geometry.get("pathing_step")
    size, start = geometry.get("map_size"), geometry.get("player_start_location")
    if (
        not isinstance(grid, list)
        or not grid
        or not isinstance(grid[0], list)
        or not grid[0]
        or not isinstance(step, (int, float))
        or isinstance(step, bool)
        or not isfinite(step)
        or step <= 0
        or not isinstance(size, dict)
        or not isinstance(start, dict)
    ):
        return ()
    width, height, sx, sy = size.get("width"), size.get("height"), start.get("x"), start.get("y")
    if not (_number(width) and _number(height) and _number(sx) and _number(sy)):
        return ()
    if width <= 0 or height <= 0 or not (0 <= sx < width and 0 <= sy < height):
        return ()
    rows, cols = len(grid), len(grid[0])
    if rows != ceil(height / step) or cols != ceil(width / step) or rows * cols > 65536:
        return ()
    if any(not isinstance(row, list) or len(row) != cols or any(v not in (0, 1) for v in row) for row in grid):
        return ()
    cells = [(x, y) for y, row in enumerate(grid) for x, value in enumerate(row) if value]
    if not cells:
        return ()

    def point(cell: tuple[int, int]) -> Point2:
        return Point2(cell[0] * step, cell[1] * step)

    origin = Point2(sx, sy)
    first = min(cells, key=lambda c: point(c).distance(origin))
    if point(first).distance(origin) > max(8, 2 * step):
        return ()
    reached = {first}
    queue = deque([first])
    while queue:
        x, y = queue.popleft()
        for cell in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            a, b = cell
            if 0 <= a < cols and 0 <= b < rows and grid[b][a] and cell not in reached:
                reached.add(cell)
                queue.append(cell)
    reachable = [point(c) for c in sorted(reached)]
    if coverage_cells:
        return tuple(reachable)
    sites: list[Point2] = []

    def add(target: Point2, tolerance: float) -> None:
        selected = min(reachable, key=lambda p: p.distance(target))
        if selected.distance(target) <= tolerance and all(selected.distance(p) > 12 for p in sites):
            sites.append(selected)

    resources = geometry.get("vespene_geysers") or geometry.get("mineral_fields") or []
    clusters: list[list[Point2]] = []
    for raw in resources if isinstance(resources, list) else []:
        if not isinstance(raw, dict) or any(
            not isinstance(raw.get(k), (int, float)) or not isfinite(raw[k]) for k in ("x", "y")
        ):
            continue
        p = Point2(raw["x"], raw["y"])
        for cluster in clusters:
            if any(p.distance(q) <= 15 for q in cluster):
                cluster.append(p)
                break
        else:
            clusters.append([p])
    for cluster in clusters[:32]:
        add(Point2(sum(p.x for p in cluster) / len(cluster), sum(p.y for p in cluster) / len(cluster)), 10)
    if resources_only:
        return tuple(sites)
    spacing = max(32, max(width, height) / 8)
    for y in range(ceil(height / spacing)):
        for x in range(ceil(width / spacing)):
            add(Point2(min(width - 1, (x + 0.5) * spacing), min(height - 1, (y + 0.5) * spacing)), spacing * 0.6)
    return tuple(sites[:96])
