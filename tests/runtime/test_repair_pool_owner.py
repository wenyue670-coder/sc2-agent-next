import pytest

from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import unit


@pytest.mark.parametrize("owner", [1, -1])
def test_foreign_units_never_enter_pool(owner):
    pool = UnitPool()
    pool.sync_from_state([unit("ours"), unit("foreign", owner=owner)])
    assert pool.known_refs() == {"ours"}


@pytest.mark.parametrize("location", ["free", "user", "flow"])
def test_loss_of_ownership_removes_existing_ref(location):
    pool = UnitPool()
    original = unit()
    pool.sync_from_state([original])
    if location == "user":
        pool.user_takeover("u")
    if location == "flow":
        pool.lease("g", [original])
    pool.sync_from_state([unit(owner=1)])
    assert pool.known_refs() == set()
    assert pool.flow_leased == {}


def test_foreign_lease_is_rejected_before_any_change():
    pool = UnitPool()
    own = unit()
    pool.sync_from_state([own])
    with pytest.raises(ValueError):
        pool.lease("g", [own, unit("foreign", owner=1)])
    assert pool.free == {"u": own}
    assert pool.flow_leased == {}
