"""M3 region / map-model tests (ADR-0008, ADR-0027 §4)."""

from __future__ import annotations

import pytest

from game import GridPos, Placement, Point2
from tactical_map import MapModel, Region


def test_region_world_center_matches_sc2_rectangle_convention() -> None:
    region = Region("main_base", GridPos(14, 14), GridPos(147, 119))
    assert region.center == Point2(81.0, 67.0)
    assert region.width == 134
    assert region.height == 106


def test_region_anchor_overrides_geometric_center() -> None:
    region = Region(
        "main_base",
        GridPos(0, 0),
        GridPos(9, 9),
        anchor=Point2(3.0, 4.0),
    )
    assert region.center == Point2(3.0, 4.0)


def test_region_contains_grid_and_point() -> None:
    region = Region("main_base", GridPos(2, 3), GridPos(5, 7))
    assert region.contains_grid(GridPos(2, 3))
    assert region.contains_grid(GridPos(5, 7))
    assert not region.contains_grid(GridPos(6, 7))
    assert region.contains_point(Point2(5.999, 7.999))
    assert not region.contains_point(Point2(6.0, 7.0))


def test_map_model_resolves_region_and_validates_bounds() -> None:
    model = MapModel(
        "fixture",
        16,
        16,
        regions=(Region("main", GridPos(0, 0), GridPos(7, 7)),),
    )
    assert model.region("main").width == 8
    region = model.region_at(GridPos(3, 3))
    assert region is not None
    assert region.region_id == "main"
    assert model.region_at(GridPos(8, 8)) is None

    with pytest.raises(ValueError, match="out of map bounds"):
        MapModel(
            "bad",
            8,
            8,
            regions=(Region("main", GridPos(0, 0), GridPos(9, 9)),),
        )


def test_placement_footprint_fixtures_sizes_2_3_5() -> None:
    depot = Placement.explicit(GridPos(0, 0), 2)
    barracks = Placement.explicit(GridPos(2, 2), 3)
    cc = Placement.explicit(GridPos(6, 6), 5)
    assert depot.br == GridPos(1, 1)
    assert barracks.br == GridPos(4, 4)
    assert cc.br == GridPos(10, 10)
    assert not depot.overlaps(barracks)
    assert not barracks.overlaps(cc)
    assert depot.overlaps(Placement.explicit(GridPos(1, 0), 2))
    assert barracks.overlaps(Placement.explicit(GridPos(1, 4), 2))
    assert cc.overlaps(Placement.explicit(GridPos(10, 6), 2))
