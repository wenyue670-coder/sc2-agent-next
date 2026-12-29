"""B3: group views must follow the actual pool, not the last group operation."""

from __future__ import annotations

from game import Point2, UnitInstance
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool

TYPE = "terran/scv"


def _units(count: int) -> list[UnitInstance]:
    return [
        UnitInstance(
            unit_ref=f"w{index}",
            type_ref=TYPE,
            owner=0,
            pos=Point2(float(index), 0.0),
            hp=45,
            hp_max=45,
        )
        for index in range(count)
    ]


def _manager(count: int) -> tuple[UnitPool, GroupManager]:
    pool = UnitPool()
    pool.sync_from_state(_units(count))
    manager = GroupManager(pool)
    manager.create_group("G1", {TYPE: {"min": 1, "target": 3, "max": 3}}, _units(count))
    return pool, manager


def test_refresh_views_recomputes_after_deaths() -> None:
    pool, manager = _manager(3)
    assert len(manager.get("G1").leased_units) == 3
    pool.sync_from_state(_units(1))  # two units died
    assert manager.get("G1").current_count(TYPE) == 3, "cached view is expected to be stale here"
    manager.refresh_views()
    assert manager.get("G1").leased_units == ["w0"]
    assert manager.get("G1").current_count(TYPE) == 1


def test_refresh_views_clears_an_empty_group() -> None:
    pool, manager = _manager(3)
    pool.sync_from_state([])
    manager.refresh_views()
    group = manager.get("G1")
    assert group.leased_units == []
    assert group.unit_counts == {}
    assert group.center is None


def test_refresh_views_skips_released_groups() -> None:
    pool, manager = _manager(3)
    manager.release("G1")
    pool.sync_from_state([])
    manager.refresh_views()  # must not raise or resurrect the released group
    assert manager.get("G1").status == "released"
    assert manager.get("G1").leased_units == []


def test_drop_removes_only_a_released_group() -> None:
    pool, manager = _manager(3)
    try:
        manager.drop("G1")
    except ValueError:
        pass
    else:  # pragma: no cover - the assertion below documents the contract
        raise AssertionError("drop must refuse a live group")
    manager.release("G1")
    manager.drop("G1")
    assert "G1" not in manager.groups
