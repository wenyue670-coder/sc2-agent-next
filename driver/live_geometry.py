"""Capture map data once. Source expansion anchors from the native map analysis."""

from typing import Any


def _sites(bot: Any) -> list[list[float]]:
    try:
        return [[float(p.x), float(p.y)] for p in bot.expansion_locations_list]
    except (AssertionError, AttributeError):
        return []


def live_geometry(self: Any) -> dict[str, Any]:
    info = self.game_info
    pathing = info.pathing_grid.data_numpy
    height, width = pathing.shape
    step = max(1, (max(width, height) + 127) // 128)
    sampled = [[int(bool(pathing[y, x])) for x in range(0, width, step)] for y in range(0, height, step)]
    height_map = getattr(info, "terrain_height", None)
    sampled_height: list[list[float]] = []
    if height_map is not None:
        height_data = height_map.data_numpy
        sampled_height = [[float(height_data[y, x]) for x in range(0, width, step)] for y in range(0, height, step)]
    pa = info.playable_area
    own_start = getattr(self, "start_location", None)
    return {
        "expansion_sites": _sites(self),
        "map_size": {"width": width, "height": height},
        "playable_area": {
            "tl": {"x": pa.x, "y": pa.y},
            "br": {"x": pa.x + pa.width, "y": pa.y + pa.height},
        },
        # A single-tile ramp can disappear from the strided display layers.
        "navigation_rows": ["".join("1" if value else "0" for value in row) for row in pathing]
        if step > 1 and width * height <= 65536
        else [],
        "pathing": sampled,
        "pathing_step": step,
        "height": sampled_height,
        "height_step": step,
        # SC2's start_raw.start_locations holds the ENEMY starts only; our own
        # start is a separate field. Passing only the list downstream made a
        # 1v1 ladder map look like it had a single start location.
        "player_start_location": (
            {"x": float(own_start.x), "y": float(own_start.y)} if own_start is not None else None
        ),
        "start_locations": [{"x": float(p.x), "y": float(p.y)} for p in getattr(info, "start_locations", [])],
        "mineral_fields": [
            {"x": float(m.position.x), "y": float(m.position.y)} for m in getattr(self, "mineral_field", [])
        ],
        "vespene_geysers": [
            {"x": float(g.position.x), "y": float(g.position.y)} for g in getattr(self, "vespene_geyser", [])
        ],
    }
