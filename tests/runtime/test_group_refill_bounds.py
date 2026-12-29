"""B2 regression: refill requests the shortfall, never another full target batch.

Before this fix ``refill_from_pool`` put the absolute ``target`` into the allocation
request.  The allocator's ``current`` starts at zero because it only sees the free
candidates, so every call tried to take another ``target`` units: a group with
target=3 grew 3 -> 6 -> 9 -> 12 and the pipeline drains the whole free pool at 4 units
per frame.
"""

from __future__ import annotations

from game import Point2, UnitInstance
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool

TYPE = "terran/marine"


def _units(count: int, prefix: str = "m") -> list[UnitInstance]:
    return [
        UnitInstance(
            unit_ref=f"{prefix}{index}",
            type_ref=TYPE,
            owner=0,
            pos=Point2(float(index), 0.0),
            hp=45,
            hp_max=45,
        )
        for index in range(count)
    ]


def _group(pool_size: int, target: int, max_: int) -> tuple[UnitPool, GroupManager]:
    pool = UnitPool()
    pool.sync_from_state(_units(pool_size))
    manager = GroupManager(pool)
    manager.create_group_from_pool(
        "G1",
        {TYPE: {"min": 0, "target": target, "max": max_}},
        free_units=pool.free_units(),
    )
    return pool, manager


def test_repeated_refill_never_exceeds_target() -> None:
    pool, manager = _group(pool_size=10, target=3, max_=4)
    for _ in range(5):
        manager.refill_from_pool("G1", free_units=pool.free_units())
    assert len(manager.get("G1").leased_units) == 3
    assert len(pool.free) == 7


def test_refill_never_exceeds_max_even_if_target_is_higher() -> None:
    pool, manager = _group(pool_size=10, target=5, max_=4)
    for _ in range(5):
        manager.refill_from_pool("G1", free_units=pool.free_units())
    assert len(manager.get("G1").leased_units) == 4
    assert len(pool.free) == 6


def test_refill_uses_live_pool_membership_not_the_stale_cached_view() -> None:
    """A dead unit must not keep the group "full" forever (B2 decoupled from B3)."""
    pool, manager = _group(pool_size=10, target=3, max_=3)
    group = manager.get("G1")
    assert group.current_count(TYPE) == 3  # cached view still says 3
    survivors = [_units(1)[0], *_units(10)[3:]]  # keep only m0 from the group
    pool.sync_from_state(survivors)
    taken = manager.refill_from_pool("G1", free_units=pool.free_units())
    assert len(taken) == 2, "the two dead members must be replaced from the free pool"
    assert len(manager.get("G1").leased_units) == 3


def test_full_group_refill_is_a_noop_for_the_free_pool() -> None:
    pool, manager = _group(pool_size=10, target=4, max_=4)
    free_before = len(pool.free)
    for _ in range(3):
        assert manager.refill_from_pool("G1", free_units=pool.free_units()) == []
    assert len(pool.free) == free_before
