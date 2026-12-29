"""spec-006 TaskAllocator fixtures."""

from __future__ import annotations

from game.coordinates import Point2
from runtime.allocator import AllocationRequest, TaskAllocator, Unit


def marines(n: int, offset: float = 0.0) -> list[Unit]:
    return [Unit(id=f"m{i:02d}", type_ref="terran/marine", pos=Point2(offset + float(i), 0.0)) for i in range(n)]


def req(
    group_id: str,
    *,
    min_: int = 0,
    target: int | None = None,
    max_: int | None = None,
    share: int | None = None,
    seq: int = 0,
    priority: str = "strategy",
    reason: str = "create",
    anchor: Point2 | None = None,
) -> AllocationRequest:
    return AllocationRequest(
        request_id=f"req-{group_id}-{seq}",
        group_id=group_id,
        reason=reason,
        composition={"terran/marine": {"min": min_, "target": target, "max": max_}},
        anchor=anchor if anchor is not None else Point2(0, 0),
        priority=priority,
        share=share,
        seq=seq,
    )


def test_fixture_1_share_60_40() -> None:
    units = marines(8)
    result = TaskAllocator().allocate(
        units,
        [req("A", share=60, seq=0), req("B", share=40, seq=1)],
    )
    assert len(result.for_group("A")) == 5
    assert len(result.for_group("B")) == 3


def test_fixture_2_implicit_equal_split() -> None:
    units = marines(7)
    result = TaskAllocator().allocate(
        units,
        [req("A", seq=0, priority="safety"), req("B", seq=1)],
    )
    assert len(result.for_group("A")) == 4
    assert len(result.for_group("B")) == 3
    assert "ALLOCATION_IMPLICIT_EQUAL_SPLIT" in result.warnings


def test_fixture_3_max_cap_reflows() -> None:
    units = marines(8)
    result = TaskAllocator().allocate(
        units,
        [
            req("A", target=10**9, max_=2, share=60, seq=0),
            req("B", target=10**9, max_=10**9, share=40, seq=1),
        ],
    )
    assert len(result.for_group("A")) == 2
    assert len(result.for_group("B")) == 6


def test_fixture_4_min_then_share() -> None:
    units = marines(8)
    result = TaskAllocator().allocate(
        units,
        [
            req("A", min_=4, share=60, seq=0),
            req("B", min_=3, share=40, seq=1),
        ],
    )
    assert len(result.for_group("A")) == 5
    assert len(result.for_group("B")) == 3


def test_fixture_5_exclusive_and_shared() -> None:
    # A matches first 8, B matches last 6 (intersection indices 4-7).
    # Regions model the eligibility sets: A-only 0-3, shared 4-7, B-only 8-9.
    units = []
    for i in range(10):
        if i < 4:
            region = "a"
        elif i < 8:
            region = "shared"
        else:
            region = "b"
        units.append(Unit(id=f"m{i:02d}", type_ref="terran/marine", pos=Point2(float(i), 0.0), data={"region": region}))
    req_a = req("A", target=6, max_=6, share=50, seq=0)
    req_a.filters = {"regions": ["a", "shared"]}
    req_b = req("B", target=4, max_=4, share=50, seq=1)
    req_b.filters = {"regions": ["b", "shared"]}
    result = TaskAllocator().allocate(units, [req_a, req_b])
    assert len(result.for_group("A")) == 6
    assert len(result.for_group("B")) == 4


def test_fixture_6_priority_and_gap() -> None:
    units = marines(10)
    result = TaskAllocator().allocate(
        units,
        [
            req("A", min_=8, priority="safety", seq=0),
            req("B", min_=4, priority="strategy", seq=1),
        ],
    )
    assert len(result.for_group("A")) == 8
    assert len(result.for_group("B")) == 2
    assert result.gaps["B"]["terran/marine"] == 2


def test_fixture_7_split_success() -> None:
    units = marines(10)
    result = TaskAllocator().allocate(
        units,
        [
            req("A", min_=4, target=4, max_=4, reason="split_child", seq=0),
            req("B", min_=4, target=4, max_=4, reason="split_child", seq=1),
        ],
    )
    assert not result.failed_split
    assert len(result.for_group("A")) == 4
    assert len(result.for_group("B")) == 4
    # Source remaining 2 is implicit; caller retains unassigned units.


def test_fixture_8_split_failure_atomic() -> None:
    units = marines(6)
    result = TaskAllocator().allocate(
        units,
        [
            req("A", min_=4, target=4, max_=4, reason="split_child", seq=0),
            req("B", min_=4, target=4, max_=4, reason="split_child", seq=1),
        ],
    )
    assert result.failed_split


def test_fixture_9_overcommit_normalize() -> None:
    units = marines(8)
    result = TaskAllocator().allocate(
        units,
        [req("A", share=60, seq=0), req("B", share=60, seq=1)],
    )
    assert len(result.for_group("A")) == 4
    assert len(result.for_group("B")) == 4
    assert "ALLOCATION_OVERCOMMIT" in result.warnings


def test_fixture_10_tie_break_deterministic() -> None:
    units = marines(8)
    results = [
        TaskAllocator().allocate(units, [req("A", share=100, seq=0), req("B", share=0, seq=1)]) for _ in range(100)
    ]
    first = results[0].for_group("A")
    assert all(r.for_group("A") == first for r in results)
