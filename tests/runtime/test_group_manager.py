"""Group lifecycle tests (spec-001)."""

from __future__ import annotations

from game import Point2, UnitInstance
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _units(n: int) -> list[UnitInstance]:
    return [
        UnitInstance(
            unit_ref=f"m{i}",
            type_ref="terran/marine",
            owner=0,
            pos=Point2(float(i), 0.0),
            hp=45,
            hp_max=45,
        )
        for i in range(n)
    ]


def test_create_release() -> None:
    pool = UnitPool()
    pool.sync_from_state(_units(5))
    gm = GroupManager(pool)
    state = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 3, "max": 3}}, _units(3))
    assert state.status == "ready"
    assert len(state.leased_units) == 3
    assert len(pool.flow_leased.get("G1", {})) == 3
    gm.release("G1")
    assert state.status == "released"
    assert len(pool.free) == 5


def test_attach_detach_keeps_lease() -> None:
    pool = UnitPool()
    pool.sync_from_state(_units(3))
    gm = GroupManager(pool)
    state = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 3, "max": 3}}, _units(3))
    gm.attach_strategy("G1", "s1")
    assert state.status == "active"
    assert state.bound_strategy_instance_id == "s1"
    gm.detach_strategy("G1")
    assert state.status == "ready"
    assert len(pool.flow_leased["G1"]) == 3


def test_reengage_user_unit_returns_to_active_group() -> None:
    pool = UnitPool()
    units = _units(3)
    pool.sync_from_state(units)
    gm = GroupManager(pool)
    state = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 3, "max": 3}}, units)
    gm.attach_strategy("G1", "s1")
    assert gm.user_takeover("G1", "m0") is True
    assert "m0" in pool.user_leased
    assert "m0" not in state.leased_units
    assert gm.reengage_user_unit("G1", "m0") is True
    assert "m0" in state.leased_units
    assert "m0" not in pool.user_leased


def test_reengage_requires_active_group() -> None:
    pool = UnitPool()
    units = _units(1)
    pool.sync_from_state(units)
    gm = GroupManager(pool)
    gm.create_group("G1", {"terran/marine": {"min": 1, "target": 1, "max": 1}}, units)
    assert gm.user_takeover("G1", "m0") is True
    assert gm.reengage_user_unit("G1", "m0") is False
    assert "m0" in pool.user_leased
