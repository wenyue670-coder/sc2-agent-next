"""T09A: pending supply belongs to us and has explicit unfinished progress."""

from types import SimpleNamespace

import pytest

from mechanics import get_mechanics
from planner import ProductionModule, ProductionSpec, simulate
from planner.supply import has_pending_supply
from tests.support.repair_fixtures import CATALOG, building, state


@pytest.mark.parametrize(
    "owner,progress,expected",
    [
        (0, 0.0, True),
        (0, 0.5, True),
        (0, 1.0, False),
        (0, None, False),
        (1, 0.5, False),
        (-1, 0.5, False),
        (1, None, False),
        (-1, None, False),
    ],
)
def test_pending_structure_requires_own_explicit_unfinished_progress(owner, progress, expected):
    observed = building("observed", "terran/supply_depot", owner=owner, progress=progress)
    sim = SimpleNamespace(buildings=[observed])
    assert has_pending_supply(sim, "structure", "terran/supply_depot", lambda _: 0) is expected


def test_other_structure_type_is_not_pending_supply():
    observed = building("gas", "terran/refinery", progress=0.5)
    sim = SimpleNamespace(buildings=[observed])
    assert not has_pending_supply(sim, "structure", "terran/supply_depot", lambda _: 0)


@pytest.mark.parametrize("count", [0, 1, 2])
def test_unit_provider_still_uses_the_supplied_queue_counter(count):
    calls = []

    def queued_count(type_ref):
        calls.append(type_ref)
        return count

    assert has_pending_supply(SimpleNamespace(buildings=[]), "unit", "zerg/overlord", queued_count) is (count > 0)
    assert calls == ["zerg/overlord"]


@pytest.mark.parametrize(
    "owner,progress,expected_builds",
    [(1, 0.5, 1), (-1, 0.5, 1), (0, None, 1), (0, 0.5, 0), (0, 1.0, 1)],
)
def test_keep_supply_only_suppresses_for_our_actual_pending_structure(owner, progress, expected_builds):
    observed = building("observed", "terran/supply_depot", owner=owner, progress=progress)
    initial = state(used=14, cap=15, buildings=[observed])
    spec = ProductionSpec(modules=[ProductionModule(instance_id="p", module_ref="p", params={"keep_supply": 2})])
    projection = simulate(initial, spec, get_mechanics("terran"), 1, CATALOG)
    started = [
        event
        for event in projection.events
        if event.kind == "build_started" and event.payload.get("type_ref") == "terran/supply_depot"
    ]
    assert len(started) == expected_builds
    if owner != 0:
        for snapshot in projection.states:
            assert next(b for b in snapshot.buildings if b.building_ref == "observed") == observed
