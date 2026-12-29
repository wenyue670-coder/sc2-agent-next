from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool
from tests.support.repair_fixtures import unit


def test_same_ref_motion_and_type_change_refresh_group_view():
    first = unit()
    pool = UnitPool()
    pool.sync_from_state([first])
    groups = GroupManager(pool)
    group = groups.create_group("g", {}, [first])
    pool.sync_from_state([unit(type_ref="terran/medivac", x=100, hp=5)])
    groups.refresh_views()
    assert group.center is not None
    assert group.center.x == 100
    assert group.unit_counts == {"terran/medivac": 1}
    assert group.leased_units == ["u"]


def test_empty_and_released_group_stay_empty():
    first = unit()
    pool = UnitPool()
    pool.sync_from_state([first])
    groups = GroupManager(pool)
    group = groups.create_group("g", {}, [first])
    groups.release("g")
    groups.refresh_views()
    assert group.status == "released"
    assert group.center is None and group.unit_counts == {}
