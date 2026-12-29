import pytest

from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import unit


@pytest.mark.parametrize("location", ["free", "user", "flow"])
def test_current_frame_replaces_snapshot_without_changing_owner(location):
    first = unit()
    current = unit(type_ref="terran/medivac", x=100, hp=5, orders=({"ability": "MOVE"},))
    pool = UnitPool()
    pool.sync_from_state([first])
    if location == "user":
        pool.user_takeover("u")
    if location == "flow":
        pool.lease("g", [first])
    pool.sync_from_state([current])
    actual = pool.free if location == "free" else pool.user_leased if location == "user" else pool.flow_leased["g"]
    assert actual["u"] is current
    assert sum("u" in bucket for bucket in [pool.free, pool.user_leased, *pool.flow_leased.values()]) == 1


def test_generator_input_has_same_semantics_as_tuple():
    pool = UnitPool()
    current = unit()
    pool.sync_from_state(u for u in [current])
    assert pool.free == {"u": current}


def test_death_clears_every_pool():
    first = unit()
    pool = UnitPool()
    pool.sync_from_state([first])
    pool.lease("g", [first])
    pool.sync_from_state([])
    assert pool.known_refs() == set()
