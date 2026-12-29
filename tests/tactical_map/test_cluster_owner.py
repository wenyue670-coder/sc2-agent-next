"""Clusters must be able to tell our army from theirs (ADR-0011 selectors, spec-003 §4.3).

UnitFilter used to carry only type-level dimensions, so cluster_centers merged friendly
and hostile units into the same blob. That is the one thing a "where is the army" overlay
must never do, and it is why the cockpit's cluster layer could not be built.
"""

from __future__ import annotations

import pytest

from game import GameCatalog, GameState, MapLayer, PlayerState, Point2, UnitInstance
from tactical_map import MapModel, SpatialIndex, UnitFilter


@pytest.fixture(scope="module")
def catalog() -> GameCatalog:
    return GameCatalog.load_all()


def _state() -> GameState:
    # Two armies far apart, plus workers sitting on top of our army to prove they can be
    # excluded without also removing the soldiers standing there.
    units = (
        UnitInstance("o1", "terran/marine", 0, Point2(2.0, 2.0), 45.0, 45.0),
        UnitInstance("o2", "terran/marine", 0, Point2(3.0, 3.0), 45.0, 45.0),
        UnitInstance("w1", "terran/scv", 0, Point2(2.5, 2.5), 45.0, 45.0),
        UnitInstance("e1", "terran/marine", 1, Point2(30.0, 30.0), 45.0, 45.0),
        UnitInstance("e2", "terran/marine", 1, Point2(31.0, 31.0), 45.0, 45.0),
    )
    return GameState(
        seq=0,
        game_time=0.0,
        tick=0,
        players={0: PlayerState(0, "terran", 50, 0, 5, 15)},
        units=units,
        buildings=(),
        map_layers={"visibility": MapLayer("visibility", 40, 40, default=2)},
    )


@pytest.fixture()
def index(catalog: GameCatalog) -> SpatialIndex:
    return SpatialIndex(_state(), MapModel("fixture", 40, 40, regions=()), catalog)


def test_owner_filter_separates_the_two_armies(index: SpatialIndex) -> None:
    whole_map = Point2(0.0, 0.0)
    ours = index.cluster_centers(whole_map, UnitFilter(owner=0), radius=6.0)
    theirs = index.cluster_centers(whole_map, UnitFilter(owner=1), radius=6.0)
    assert len(ours) == 1 and len(theirs) == 1
    assert ours[0].x < 10 and theirs[0].x > 20, (ours, theirs)


def test_without_an_owner_the_two_armies_are_still_two_clusters(index: SpatialIndex) -> None:
    """Distance alone happens to separate these two; owner is what makes it guaranteed."""
    both = index.cluster_centers(Point2(0.0, 0.0), UnitFilter(), radius=6.0)
    assert len(both) == 2


def test_an_owner_with_no_units_yields_no_clusters(index: SpatialIndex) -> None:
    assert index.cluster_centers(Point2(0.0, 0.0), UnitFilter(owner=7), radius=6.0) == ()


def test_workers_can_be_excluded_without_losing_the_army(index: SpatialIndex, catalog: GameCatalog) -> None:
    workers = tuple(entry.id for entry in catalog.units.where(role="worker"))
    assert "terran/scv" in workers
    centers = index.cluster_centers(Point2(0.0, 0.0), UnitFilter(owner=0, exclude_types=workers), radius=6.0)
    assert len(centers) == 1, "the marines standing next to the SCV must survive the exclusion"


def test_owner_is_part_of_the_cache_key(index: SpatialIndex) -> None:
    """Same scope and radius, different owner: a shared cache entry would return the wrong army."""
    whole_map = Point2(0.0, 0.0)
    ours = index.cluster_centers(whole_map, UnitFilter(owner=0), radius=6.0)
    theirs = index.cluster_centers(whole_map, UnitFilter(owner=1), radius=6.0)
    assert ours != theirs
    assert index.cluster_centers(whole_map, UnitFilter(owner=0), radius=6.0) == ours
