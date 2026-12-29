"""M3 spatial tool tests (spec-003 §4.4; M3-2/3/4)."""

from __future__ import annotations

import pytest

from game import (
    BuildingInstance,
    GameCatalog,
    GameState,
    GridPos,
    MapLayer,
    Placement,
    PlayerState,
    Point2,
    UnitInstance,
)
from tactical_map import MapModel, Region, SpatialIndex, UnitFilter


@pytest.fixture(scope="module")
def catalog() -> GameCatalog:
    return GameCatalog.load_all()


def make_state(seq: int = 0) -> GameState:
    player = PlayerState(1, "terran", 50, 0, 12, 15)
    units = (
        UnitInstance("u1", "terran/marine", 1, Point2(1.0, 1.0), 45.0, 45.0),
        UnitInstance("u2", "terran/marine", 1, Point2(3.0, 3.0), 45.0, 45.0),
        UnitInstance("u3", "terran/marine", 1, Point2(1.0, 1.0), 45.0, 45.0),
        UnitInstance("u4", "terran/medivac", 1, Point2(8.0, 8.0), 150.0, 150.0),
        UnitInstance("u5", "terran/scv", 1, Point2(4.0, 0.0), 45.0, 45.0),
    )
    building = BuildingInstance(
        "b1",
        "terran/command_center",
        1,
        Placement.explicit(GridPos(5, 5), 5),
        1500.0,
        1500.0,
    )
    layer = MapLayer("visibility", 16, 16, default=2)
    return GameState(
        seq=seq,
        game_time=float(seq),
        tick=seq * 4,
        players={1: player},
        units=units,
        buildings=(building,),
        map_layers={"visibility": layer},
    )


@pytest.fixture()
def model() -> MapModel:
    return MapModel(
        "fixture",
        16,
        16,
        regions=(
            Region("main", GridPos(0, 0), GridPos(7, 7)),
            Region("far", GridPos(8, 8), GridPos(15, 15)),
        ),
    )


@pytest.fixture()
def index(model: MapModel, catalog: GameCatalog) -> SpatialIndex:
    return SpatialIndex(make_state(), model, catalog)


def test_region_center(index: SpatialIndex) -> None:
    assert index.region_center("main") == Point2(4.0, 4.0)
    assert index.region_center(Region("far", GridPos(8, 8), GridPos(15, 15))) == Point2(12.0, 12.0)
    with pytest.raises(KeyError):
        index.region_center("missing")


def test_group_center_is_centroid(index: SpatialIndex) -> None:
    marine = UnitFilter(type_in=("terran/marine",))
    units = [u for u in make_state().units if marine.matches(index._catalog.units[u.type_ref])]
    assert index.group_center(units) == Point2(5.0 / 3.0, 5.0 / 3.0)


def test_empty_group_center_and_distance_are_none(index: SpatialIndex) -> None:
    assert index.group_center([]) is None
    assert index.distance(None, Point2(1.0, 1.0)) is None
    assert index.distance_between(Point2(0.0, 0.0), None) is None


def test_nearest_units_distance_then_unit_ref_tie_break(index: SpatialIndex) -> None:
    marine = UnitFilter(type_in=("terran/marine",))
    target = Point2(0.0, 0.0)
    assert index.nearest_units(target, marine, 2) == ("u1", "u3")
    assert index.nearest_units(target, marine, 0) == ()
    assert index.nearest_units(target, UnitFilter(), 4)[0] == "u1"


def test_cluster_centers_deterministic_greedy(index: SpatialIndex) -> None:
    marine = UnitFilter(type_in=("terran/marine",))
    centers = index.cluster_centers("main", marine, radius=3.0)
    assert centers == (Point2(5.0 / 3.0, 5.0 / 3.0),)
    all_units = index.cluster_centers(Point2(0.0, 0.0), UnitFilter(), radius=3.0)
    # Two clusters: marines at (1,1)/(3,3) and scv at (4,0) chain into one under
    # greedy merge radius 3; medivac at (8,8) is a second cluster.
    assert len(all_units) == 2
    assert all_units == index.cluster_centers(Point2(0.0, 0.0), UnitFilter(), radius=3.0)


def test_same_seq_caches_and_new_seq_invalidates(index: SpatialIndex) -> None:
    marine = UnitFilter(type_in=("terran/marine",))
    target = Point2(0.0, 0.0)
    first = index.nearest_units(target, marine, 2)
    assert index.nearest_units(target, marine, 2) == first
    cache_size_before = len(index._cache)
    index.rebind(make_state(seq=1))
    assert len(index._cache) == 0
    assert index.nearest_units(target, marine, 2) == first
    assert len(index._cache) > 0
    assert cache_size_before > 0


def test_layer_query_is_read_only(index: SpatialIndex) -> None:
    from tactical_map import get_layer

    state = index._state
    assert get_layer(state, "visibility", GridPos(0, 0)) == 2
    assert get_layer(state, "missing_layer", GridPos(0, 0), default=None) is None


def test_filters_use_catalog_capabilities(index: SpatialIndex) -> None:
    workers = index.nearest_units(
        Point2(0.0, 0.0),
        UnitFilter(capability="gather_gas"),
        10,
    )
    assert workers == ("u5",)
    excluded = index.nearest_units(
        Point2(0.0, 0.0),
        UnitFilter(exclude_types=("terran/scv",)),
        10,
    )
    assert "u5" not in excluded
