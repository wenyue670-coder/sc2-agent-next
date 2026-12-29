"""Real map geometry region recognition tests."""

from __future__ import annotations

from planning import PlanningState, PlanningUnit, regions_from_geometry


def test_regions_from_geometry_uses_own_units_for_main() -> None:
    geometry = {
        "map_size": {"width": 256, "height": 256},
        "start_locations": [{"x": 30.0, "y": 30.0}, {"x": 220.0, "y": 220.0}],
        "pathing": [
            [1, 1, 1, 1, 1],
            [1, 1, 1, 1, 1],
            [0, 0, 1, 0, 0],
            [1, 1, 1, 1, 1],
            [1, 1, 1, 1, 1],
        ],
        "pathing_step": 32,
    }
    state = PlanningState(
        race="terran",
        units=[
            PlanningUnit(type_ref="terran/scv", x=28.0, y=28.0, owner=0),
            PlanningUnit(type_ref="neutral/vespene_geyser", x=35.0, y=35.0, owner=-1),
        ],
    )
    regions = regions_from_geometry(geometry, state)
    by_id = {r["region_id"]: r for r in regions}
    assert "main_base" in by_id
    assert "enemy_base" in by_id
    assert "ramp" in by_id
    assert "mineral_0" in by_id
    assert "choke_0" in by_id
    # main_base should be near (30,30), enemy_base near (220,220).
    assert by_id["main_base"]["center"]["x"] < 100
    assert by_id["enemy_base"]["center"]["x"] > 100


def test_regions_require_two_start_locations() -> None:
    """Observer shape with a single entry and no own reference: nothing derivable."""
    assert regions_from_geometry({"start_locations": [{"x": 1.0, "y": 1.0}]}) == []


def test_bot_shape_uses_player_start_location_for_main_base() -> None:
    """SC2 reports only the ENEMY starts in start_locations; ours is a separate field.

    A 1v1 ladder map therefore has exactly one entry, and requiring two used to make the
    live path derive no regions at all.
    """
    geometry = {
        "map_size": {"width": 256, "height": 256},
        "player_start_location": {"x": 30.0, "y": 30.0},
        "start_locations": [{"x": 220.0, "y": 220.0}],
        "pathing": [[1, 1, 1, 1, 1] for _ in range(5)],
        "pathing_step": 32,
    }
    by_id = {r["region_id"]: r for r in regions_from_geometry(geometry)}
    assert by_id["main_base"]["center"]["x"] < 100
    assert by_id["enemy_base"]["center"]["x"] > 100
    for region_id in ("natural", "enemy_natural", "ramp"):
        assert region_id in by_id


def test_bot_shape_falls_back_to_own_units_without_player_start_location() -> None:
    geometry = {
        "map_size": {"width": 256, "height": 256},
        "start_locations": [{"x": 220.0, "y": 220.0}],
        "pathing": [[1, 1, 1, 1, 1] for _ in range(5)],
        "pathing_step": 32,
    }
    state = PlanningState(units=[PlanningUnit(type_ref="terran/scv", x=28.0, y=28.0, owner=0)])
    by_id = {r["region_id"]: r for r in regions_from_geometry(geometry, state)}
    assert by_id["main_base"]["center"]["x"] < 100
    assert by_id["enemy_base"]["center"]["x"] > 100


def test_no_enemy_start_means_no_regions() -> None:
    geometry = {
        "map_size": {"width": 256, "height": 256},
        "player_start_location": {"x": 30.0, "y": 30.0},
        "start_locations": [],
    }
    assert regions_from_geometry(geometry) == []


def test_regions_include_ground_level() -> None:
    geometry = {
        "map_size": {"width": 256, "height": 256},
        "start_locations": [{"x": 30.0, "y": 30.0}, {"x": 220.0, "y": 220.0}],
        "pathing": [[1, 1, 1, 1, 1] for _ in range(5)],
        "pathing_step": 32,
        "height": [[0.0] * 5 for _ in range(5)],
        "height_step": 32,
    }
    regions = regions_from_geometry(geometry)
    assert regions
    for region in regions:
        assert "ground_level" in region


def test_natural_uses_geyser_cluster_instead_of_midpoint() -> None:
    geometry = {
        "map_size": {"width": 256, "height": 256},
        "start_locations": [{"x": 30.0, "y": 30.0}, {"x": 220.0, "y": 220.0}],
        "pathing": [[1, 1, 1, 1, 1] for _ in range(5)],
        "pathing_step": 32,
        "vespene_geysers": [{"x": 60.0, "y": 60.0}, {"x": 64.0, "y": 64.0}],
        "mineral_fields": [
            {"x": 58.0, "y": 58.0},
            {"x": 62.0, "y": 62.0},
            {"x": 66.0, "y": 66.0},
        ],
    }
    regions = regions_from_geometry(geometry)
    by_id = {r["region_id"]: r for r in regions}
    natural = by_id["natural"]["center"]
    # Should be near the real geyser cluster, not the raw midpoint (125,125).
    assert 50 < natural["x"] < 75
    assert 50 < natural["y"] < 75
