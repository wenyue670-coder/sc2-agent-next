"""A4: under-commit quota and the allocation loop must terminate.

The v1 allocator normalized shares to 100% and then handed the whole shared pool out:
A=30/B=30 on 10 units produced 5/5 (and a naive quota patch risks a loop that never
consumes the quota).  The loop now bounds total assignments by ``n * weight_total / 100``
and carries a defensive "no progress" break so a future branch cannot hang a live frame.
"""

from __future__ import annotations

import random
import threading

from game.coordinates import Point2
from runtime.allocator import AllocationRequest, AllocationResult, TaskAllocator, Unit


def marines(n: int) -> list[Unit]:
    return [Unit(id=f"m{i:02d}", type_ref="terran/marine", pos=Point2(float(i), 0.0)) for i in range(n)]


def req(
    group_id: str,
    *,
    min_: int = 0,
    target: int | None = None,
    max_: int | None = None,
    share: int | None = None,
    seq: int = 0,
) -> AllocationRequest:
    return AllocationRequest(
        request_id=f"req-{group_id}-{seq}",
        group_id=group_id,
        reason="create",
        composition={"terran/marine": {"min": min_, "target": target, "max": max_}},
        anchor=Point2(0, 0),
        share=share,
        seq=seq,
    )


def test_declared_shares_below_100_leave_units_in_the_free_pool() -> None:
    result = TaskAllocator().allocate(marines(10), [req("A", share=30, seq=0), req("B", share=30, seq=1)])
    assert len(result.for_group("A")) == 3
    assert len(result.for_group("B")) == 3
    assert len(result.for_group("A")) + len(result.for_group("B")) == 6, "4 units stay free"
    assert "ALLOCATION_UNDERCOMMIT" in result.warnings


def test_mixed_declaration_is_filled_to_100_instead_of_truncated() -> None:
    # A declared 30%, B declared nothing -> B implicitly gets the remaining 70%.
    # Truncating by sum_declared would produce 3/0; truncating by the *computed* total (100)
    # does nothing, which is the intended 3/7.
    result = TaskAllocator().allocate(marines(10), [req("A", share=30, seq=0), req("B", seq=1)])
    assert len(result.for_group("A")) == 3
    assert len(result.for_group("B")) == 7
    assert "ALLOCATION_UNDERCOMMIT" not in result.warnings


def test_zero_shares_allocate_nothing_and_terminate() -> None:
    result = TaskAllocator().allocate(marines(5), [req("A", share=0, seq=0), req("B", share=0, seq=1)])
    assert result.for_group("A") == []
    assert result.for_group("B") == []
    assert "ALLOCATION_UNDERCOMMIT" in result.warnings


def test_fixture_1_and_2_results_are_unchanged() -> None:
    result = TaskAllocator().allocate(marines(8), [req("A", share=60, seq=0), req("B", share=40, seq=1)])
    assert (len(result.for_group("A")), len(result.for_group("B"))) == (5, 3)
    result = TaskAllocator().allocate(marines(7), [req("A", seq=0), req("B", seq=1)])
    assert (len(result.for_group("A")), len(result.for_group("B"))) == (4, 3)
    assert "ALLOCATION_IMPLICIT_EQUAL_SPLIT" in result.warnings


def _allocate_with_timeout(
    units: list[Unit], requests: list[AllocationRequest], timeout: float = 1.0
) -> AllocationResult:
    box: dict[str, AllocationResult] = {}

    def run() -> None:
        box["result"] = TaskAllocator().allocate(units, requests)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout)
    assert not worker.is_alive(), "allocate() did not return within 1s (dead loop)"
    return box["result"]


def test_random_requests_always_terminate_and_never_overallocate() -> None:
    rng = random.Random(20261018)
    for case in range(100):
        units = marines(rng.randint(0, 30))
        requests = []
        for index in range(rng.randint(0, 4)):
            requests.append(
                req(
                    f"g{index}",
                    min_=rng.randint(0, 5),
                    target=rng.choice([None, 1, 4, 10]),
                    max_=rng.choice([None, 2, 4]),
                    share=rng.choice([None, 0, 30, 60, 100]),
                    seq=index,
                )
            )
        result = _allocate_with_timeout(units, requests)
        assigned = [uid for group in result.assignments.values() for uid in group]
        assert len(assigned) == len(set(assigned)), f"case {case}: a unit was assigned twice"
        assert len(assigned) <= len(units), f"case {case}: allocated more units than exist"
