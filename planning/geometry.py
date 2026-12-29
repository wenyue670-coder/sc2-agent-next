"""Derive planning regions from real map geometry (start locations + pathing + height)."""

from __future__ import annotations

from typing import Any

from .models import PlanningState


def _distance(a: tuple[float, float], b: tuple[float, float]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _region_dict(
    region_id: str,
    cx: float,
    cy: float,
    size: int,
    width: int,
    height: int,
    label_zh: str,
    ground_level: str = "unknown",
) -> dict[str, Any]:
    half = size / 2.0
    tl_x = max(0, int(cx - half))
    tl_y = max(0, int(cy - half))
    br_x = min(width - 1, int(cx + half))
    br_y = min(height - 1, int(cy + half))
    return {
        "region_id": region_id,
        "display_name_zh": label_zh,
        "tl": {"x": tl_x, "y": tl_y},
        "br": {"x": br_x, "y": br_y},
        "center": {"x": (tl_x + br_x + 1) / 2.0, "y": (tl_y + br_y + 1) / 2.0},
        "ground_level": ground_level,
    }


def _height_value(
    height_grid: list[list[float]] | None,
    step: int,
    x: float,
    y: float,
) -> float:
    if not height_grid or step <= 0:
        return 0.0
    rows = len(height_grid)
    cols = len(height_grid[0]) if rows else 0
    if rows == 0 or cols == 0:
        return 0.0
    gx = min(cols - 1, max(0, int(x // step)))
    gy = min(rows - 1, max(0, int(y // step)))
    return float(height_grid[gy][gx])


def _ground_level(main_height: float, h: float) -> str:
    if h >= main_height + 24:
        return "high"
    if h <= main_height - 24:
        return "low"
    return "same"


def _cluster_points(points: list[tuple[float, float]], radius: float) -> list[list[tuple[float, float]]]:
    clusters: list[list[tuple[float, float]]] = []
    for p in points:
        for cluster in clusters:
            if any(_distance(p, q) <= radius for q in cluster):
                cluster.append(p)
                break
        else:
            clusters.append([p])
    return clusters


def _natural_from_resources(
    main_point: tuple[float, float],
    enemy_point: tuple[float, float],
    geysers: list[tuple[float, float]],
    minerals: list[tuple[float, float]],
    height_grid: list[list[float]] | None,
    height_step: int,
) -> tuple[float, float] | None:
    """Pick the most likely natural expansion using geyser clusters + minerals + height."""
    if not geysers:
        return None
    clusters = _cluster_points(geysers, 15.0)
    best: tuple[float, tuple[float, float]] | None = None
    main_h = _height_value(height_grid, height_step, main_point[0], main_point[1])
    for cluster in clusters:
        cx = sum(p[0] for p in cluster) / len(cluster)
        cy = sum(p[1] for p in cluster) / len(cluster)
        dist = _distance((cx, cy), main_point)
        if dist < 12 or dist > 80:
            continue
        mineral_count = sum(1 for m in minerals if _distance(m, (cx, cy)) <= 12)
        h = _height_value(height_grid, height_step, cx, cy)
        low_bonus = 5.0 if h < main_h - 16 else 0.0
        score = len(cluster) * 10.0 + mineral_count * 2.0 + low_bonus - abs(dist - 40.0) * 0.3
        if best is None or score > best[0]:
            best = (score, (cx, cy))
    if best is not None:
        return best[1]
    return None


def _enemy_natural_from_resources(
    main_point: tuple[float, float],
    enemy_point: tuple[float, float],
    geysers: list[tuple[float, float]],
    minerals: list[tuple[float, float]],
    height_grid: list[list[float]] | None,
    height_step: int,
) -> tuple[float, float] | None:
    if not geysers:
        return None
    clusters = _cluster_points(geysers, 15.0)
    best: tuple[float, tuple[float, float]] | None = None
    enemy_h = _height_value(height_grid, height_step, enemy_point[0], enemy_point[1])
    for cluster in clusters:
        cx = sum(p[0] for p in cluster) / len(cluster)
        cy = sum(p[1] for p in cluster) / len(cluster)
        dist = _distance((cx, cy), enemy_point)
        if dist < 12 or dist > 80:
            continue
        mineral_count = sum(1 for m in minerals if _distance(m, (cx, cy)) <= 12)
        h = _height_value(height_grid, height_step, cx, cy)
        low_bonus = 5.0 if h < enemy_h - 16 else 0.0
        score = len(cluster) * 10.0 + mineral_count * 2.0 + low_bonus - abs(dist - 40.0) * 0.3
        if best is None or score > best[0]:
            best = (score, (cx, cy))
    if best is not None:
        return best[1]
    return None


def _chokepoints_from_pathing(
    pathing: list[list[int]],
    step: int,
    width: int,
    height: int,
    anchor: tuple[float, float],
) -> list[dict[str, Any]]:
    """Find narrow pathable cells (<=2 pathable neighbors) near an anchor."""
    if not pathing:
        return []
    rows = len(pathing)
    cols = len(pathing[0]) if rows else 0
    candidates: list[tuple[float, float]] = []
    for y in range(rows):
        for x in range(cols):
            if not pathing[y][x]:
                continue
            neighbors = 0
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < cols and 0 <= ny < rows and pathing[ny][nx]:
                    neighbors += 1
            if neighbors <= 2:
                world_x = (x + 0.5) * step
                world_y = (y + 0.5) * step
                candidates.append((world_x, world_y))
    if not candidates:
        return []
    candidates.sort(key=lambda p: _distance(p, anchor))
    chosen = candidates[:3]
    return [_region_dict(f"choke_{i}", p[0], p[1], 6, width, height, f"路口 {i + 1}") for i, p in enumerate(chosen)]


def regions_from_geometry(geometry: dict[str, Any], state: PlanningState | None = None) -> list[dict[str, Any]]:
    """Build named regions from real map geometry.

    Start-location semantics (this is the trap): the SC2 API's ``start_raw.start_locations``
    contains the **enemy** start locations only - burnysc2 exposes exactly that list as
    ``BotAI.enemy_start_locations`` - while our own start is a separate field
    (``game_info.player_start_location`` / ``BotAI.start_location``).  On a 1v1 ladder map a
    bot therefore sees ONE start location, not two.

    So ``geometry["player_start_location"]`` is the authoritative own start when present.
    A geometry blob that carries every start inside ``start_locations`` (observer/replay
    shape, and what older callers passed) is still accepted: the entry closest to our own
    units is then treated as ours.
    """
    starts = geometry.get("start_locations") or []
    enemy_points = [(float(s["x"]), float(s["y"])) for s in starts if "x" in s and "y" in s]

    own_center: tuple[float, float] | None = None
    own_units = [u for u in (state.units if state else []) if u.owner == 0]
    if own_units:
        own_center = (
            sum(u.x for u in own_units) / len(own_units),
            sum(u.y for u in own_units) / len(own_units),
        )

    main_point: tuple[float, float] | None = None
    own_raw = geometry.get("player_start_location") or {}
    if "x" in own_raw and "y" in own_raw:
        main_point = (float(own_raw["x"]), float(own_raw["y"]))
    elif len(enemy_points) >= 2:
        # Observer/legacy shape: our own start is inside the list.
        ordered = sorted(enemy_points, key=lambda p: _distance(p, own_center)) if own_center else list(enemy_points)
        main_point = ordered[0]
        enemy_points = ordered[1:]
    elif own_center is not None:
        # Only enemy starts known: fall back to where our units actually are.
        main_point = own_center

    if main_point is None or not enemy_points:
        return []

    width = int((geometry.get("map_size") or {}).get("width", 256))
    height = int((geometry.get("map_size") or {}).get("height", 256))
    enemy_point = max(enemy_points, key=lambda p: _distance(p, main_point))

    height_grid = geometry.get("height")
    height_step = int(geometry.get("height_step", 1) or 1)
    main_h = _height_value(height_grid, height_step, main_point[0], main_point[1])
    enemy_h = _height_value(height_grid, height_step, enemy_point[0], enemy_point[1])

    geysers = [(float(g["x"]), float(g["y"])) for g in geometry.get("vespene_geysers") or [] if "x" in g and "y" in g]
    minerals = [(float(m["x"]), float(m["y"])) for m in geometry.get("mineral_fields") or [] if "x" in m and "y" in m]
    # Also use live geysers from the state when the geometry capture had none.
    if not geysers and state:
        geysers = [(u.x, u.y) for u in state.units if u.type_ref == "neutral/vespene_geyser"]

    natural_point = _natural_from_resources(main_point, enemy_point, geysers, minerals, height_grid, height_step) or (
        (main_point[0] + enemy_point[0]) / 2.0,
        (main_point[1] + enemy_point[1]) / 2.0,
    )
    enemy_natural_point = _enemy_natural_from_resources(
        main_point, enemy_point, geysers, minerals, height_grid, height_step
    ) or (
        (main_point[0] + enemy_point[0] * 3) / 4.0,
        (main_point[1] + enemy_point[1] * 3) / 4.0,
    )
    ramp_point = (
        (main_point[0] + natural_point[0]) / 2.0,
        (main_point[1] + natural_point[1]) / 2.0,
    )

    regions = [
        _region_dict(
            "main_base",
            main_point[0],
            main_point[1],
            14,
            width,
            height,
            "主基地",
            _ground_level(main_h, main_h),
        ),
        _region_dict(
            "natural",
            natural_point[0],
            natural_point[1],
            12,
            width,
            height,
            "二矿",
            _ground_level(main_h, _height_value(height_grid, height_step, natural_point[0], natural_point[1])),
        ),
        _region_dict(
            "enemy_natural",
            enemy_natural_point[0],
            enemy_natural_point[1],
            12,
            width,
            height,
            "敌方二矿",
            _ground_level(
                enemy_h, _height_value(height_grid, height_step, enemy_natural_point[0], enemy_natural_point[1])
            ),
        ),
        _region_dict(
            "enemy_base",
            enemy_point[0],
            enemy_point[1],
            14,
            width,
            height,
            "敌方主基地",
            _ground_level(enemy_h, enemy_h),
        ),
        _region_dict(
            "ramp",
            ramp_point[0],
            ramp_point[1],
            8,
            width,
            height,
            "路口/斜坡",
            _ground_level(main_h, _height_value(height_grid, height_step, ramp_point[0], ramp_point[1])),
        ),
    ]

    # Add mineral/gas field regions around each vespene geyser when known.
    for i, g in enumerate(geysers[:4]):
        regions.append(
            _region_dict(
                f"mineral_{i}",
                g[0],
                g[1],
                8,
                width,
                height,
                f"矿区 {i + 1}",
                _ground_level(main_h, _height_value(height_grid, height_step, g[0], g[1])),
            )
        )

    # Add chokepoints derived from the real pathing grid.
    pathing = geometry.get("pathing") or []
    pathing_step = int(geometry.get("pathing_step", 1) or 1)
    regions.extend(_chokepoints_from_pathing(pathing, pathing_step, width, height, ramp_point))

    return regions
