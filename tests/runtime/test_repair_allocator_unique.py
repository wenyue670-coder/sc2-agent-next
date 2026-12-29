from game import Point2
from runtime.allocator import AllocationRequest, TaskAllocator, Unit


def test_cross_pool_assignments_are_globally_unique():
    requests = [
        AllocationRequest(
            request_id=k,
            group_id=k,
            pool_key=k,
            share=100,
            composition={"terran/marine": {"min": 0, "target": 10, "max": 10}},
        )
        for k in ("A", "B")
    ]
    result = TaskAllocator().allocate([Unit("m", "terran/marine", Point2(0, 0))], requests)
    refs = [ref for group in result.assignments.values() for ref in group]
    assert len(refs) == len(set(refs)) == 1


def test_cross_pool_order_remains_deterministic():
    requests = [
        AllocationRequest(
            request_id=k,
            group_id=k,
            pool_key=k,
            share=100,
            composition={"terran/marine": {"min": 0, "target": 1, "max": 1}},
        )
        for k in ("A", "B")
    ]
    candidates = [Unit("m", "terran/marine", Point2(0, 0))]
    assert (
        TaskAllocator().allocate(candidates, requests).assignments
        == TaskAllocator().allocate(candidates, requests).assignments
    )
