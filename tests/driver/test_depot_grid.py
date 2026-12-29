"""Query the same 2x2 centre the native engine actually builds at."""

import json
import math
from pathlib import Path

import pytest
from sc2.position import Point2 as NativePoint

from tests.driver.test_supply_placement_guard import driver_fixture, run_build

OBSERVATIONS = json.loads((Path(__file__).parents[1] / "fixtures/native_depot_snap.json").read_text("utf-8"))


@pytest.mark.parametrize("case", OBSERVATIONS["observed_pairs"])
def test_recorded_query_and_native_construction_centres_must_agree(case):
    fake, issued, errors = driver_fixture()
    # Isolate measured grid alignment from the separate construction-space rule.
    fake.units[0].position = NativePoint((case["actual"][0] + 3, case["actual"][1]))
    old = NativePoint(case["submitted"])
    actual = NativePoint(case["actual"])
    queries: list[NativePoint] = []

    async def can_place(kind, points):
        return [p in (old, actual) for p in points]

    async def pathing(pairs):
        queries.extend(point for worker, point in pairs)
        return [fake.units[0].position.distance_to(point) for worker, point in pairs]

    fake.can_place = can_place
    fake.client.query_pathings = pathing
    run_build(fake)
    assert not errors and len(issued) == 1
    assert issued[0][1] == actual, "native construction must not silently move beyond the checked centre"
    assert actual in queries


def test_positive_unsnapped_path_cannot_authorize_a_blocked_native_centre():
    # The measured snap is real; this blocked-centre contrast is synthetic.
    fake, issued, errors = driver_fixture()
    old, actual = NativePoint((145.5, 32.5)), NativePoint((146, 33))

    async def can_place(kind, points):
        return [p in (old, actual) for p in points]

    async def pathing(pairs):
        return [1.0 if point == old else 0.0 for worker, point in pairs]

    fake.can_place = can_place
    fake.client.query_pathings = pathing
    run_build(fake)
    assert not issued and errors, "a positive path to a different point is insufficient"


def test_reachable_grid_alternative_wins_over_a_misleading_unsnapped_path():
    fake, issued, errors = driver_fixture()
    old, blocked, alternative = NativePoint((145.5, 32.5)), NativePoint((146, 33)), NativePoint((148, 33))

    async def can_place(kind, points):
        return [p in (old, blocked, alternative) for p in points]

    async def pathing(pairs):
        return [0.0 if point == blocked else (1.0 if point == old else 3.0) for worker, point in pairs]

    fake.can_place = can_place
    fake.client.query_pathings = pathing
    run_build(fake)
    assert not errors and issued[0][1] == alternative


def test_queries_and_submission_keep_one_bounded_grid():
    fake, issued, errors = driver_fixture()
    checked = []

    async def can_place(kind, points):
        checked.extend(points)
        return [True] * len(points)

    async def pathing(pairs):
        assert all(worker is fake.units[0] and point in checked for worker, point in pairs)
        return [3.0] * len(pairs)

    fake.can_place = can_place
    fake.client.query_pathings = pathing
    run_build(fake)
    assert not errors and len(checked) == len(set(checked)) == 81
    assert all(p.x == math.floor(p.x) and p.y == math.floor(p.y) for p in checked)
    assert issued[0][1] in checked
    assert max(p.x for p in checked) - min(p.x for p in checked) == 16
    assert max(p.y for p in checked) - min(p.y for p in checked) == 16
