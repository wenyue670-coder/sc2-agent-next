"""GroupManager advanced lifecycle tests (spec-001)."""

from __future__ import annotations

import pytest

from game import Point2, UnitInstance
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _units(n: int, prefix: str = "m") -> list[UnitInstance]:
    return [
        UnitInstance(
            unit_ref=f"{prefix}{i}",
            type_ref="terran/marine",
            owner=0,
            pos=Point2(float(i), 0.0),
            hp=45,
            hp_max=45,
        )
        for i in range(n)
    ]


def _pool_with(n: int) -> tuple[UnitPool, GroupManager]:
    pool = UnitPool()
    pool.sync_from_state(_units(n))
    return pool, GroupManager(pool)


def test_split_success() -> None:
    pool, gm = _pool_with(10)
    source = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 10, "max": 10}}, _units(10))
    children = gm.split_group(
        "G1",
        [
            {"group_id": "A", "composition": {"terran/marine": {"min": 4, "target": 4, "max": 4}}},
            {"group_id": "B", "composition": {"terran/marine": {"min": 4, "target": 4, "max": 4}}},
        ],
    )
    assert len(children) == 2
    assert len(gm.get("A").leased_units) == 4
    assert len(gm.get("B").leased_units) == 4
    assert len(source.leased_units) == 2
    assert len(pool.flow_leased) == 3  # source + A + B


def test_split_failure_atomic() -> None:
    pool, gm = _pool_with(6)
    source = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 6, "max": 6}}, _units(6))
    with pytest.raises(ValueError):
        gm.split_group(
            "G1",
            [
                {"group_id": "A", "composition": {"terran/marine": {"min": 4, "target": 4, "max": 4}}},
                {"group_id": "B", "composition": {"terran/marine": {"min": 4, "target": 4, "max": 4}}},
            ],
        )
    assert "A" not in gm.groups
    assert "B" not in gm.groups
    assert len(source.leased_units) == 6
    assert len(pool.flow_leased["G1"]) == 6


def test_split_respects_max_and_leaves_the_rest_in_the_parent() -> None:
    """A4: the old split loop took max(min,target) and ignored max entirely."""
    pool, gm = _pool_with(10)
    source = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 10, "max": 10}}, _units(10))
    gm.split_group(
        "G1",
        [{"group_id": "A", "composition": {"terran/marine": {"min": 1, "target": 10, "max": 4}}}],
    )
    assert len(gm.get("A").leased_units) == 4
    assert len(source.leased_units) == 6


def test_auto_refill_hysteresis() -> None:
    pool, gm = _pool_with(5)  # 5 free marines
    group_units = pool.free_units()[:2]
    state = gm.create_group(
        "G1",
        {"terran/marine": {"min": 4, "target": 5, "max": 5}},
        group_units,
        replenish={"enabled": True, "check_every_seconds": 10.0},
    )
    # At t=0, count 2 < min 4 -> refill to target 5 (takes 3 from free).
    taken = gm.auto_refill("G1", game_time=0.0)
    assert len(taken) == 3
    assert state.current_count("terran/marine") == 5
    # At t=5, no refill because within check_every_seconds.
    assert gm.auto_refill("G1", game_time=5.0) == []
    # After losing 2 units (count 3 < min 4), at t=11 refill back to 5.
    pool.release("G1", state.leased_units[:2])
    state.recompute(pool.group_units("G1"))
    assert state.current_count("terran/marine") == 3
    taken = gm.auto_refill("G1", game_time=11.0)
    assert len(taken) == 2  # back to 5


def test_user_takeover_removes_from_group() -> None:
    pool, gm = _pool_with(3)
    units = _units(3)
    state = gm.create_group("G1", {"terran/marine": {"min": 1, "target": 3, "max": 3}}, units)
    assert gm.user_takeover("G1", units[0].unit_ref) is True
    assert units[0].unit_ref in pool.user_leased
    assert units[0].unit_ref not in state.leased_units
    assert len(state.leased_units) == 2


def test_create_group_from_pool_uses_allocator() -> None:
    pool, gm = _pool_with(8)
    state = gm.create_group_from_pool(
        "G1",
        {"terran/marine": {"min": 0, "target": 5, "max": 5}},
        anchor=Point2(0, 0),
    )
    assert len(state.leased_units) == 5
    assert len(pool.free) == 3


def test_invalid_attach_from_released() -> None:
    pool, gm = _pool_with(3)
    gm.create_group("G1", {"terran/marine": {"min": 1, "target": 3, "max": 3}}, _units(3))
    gm.release("G1")
    with pytest.raises(ValueError):
        gm.attach_strategy("G1", "s1")
