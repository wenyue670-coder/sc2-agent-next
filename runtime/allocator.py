"""Deterministic TaskAllocator (spec-006)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from game.coordinates import Point2


@dataclass(frozen=True, slots=True)
class Unit:
    id: str
    type_ref: str
    pos: Point2
    data: Any = None


@dataclass(slots=True)
class AllocationRequest:
    request_id: str
    group_id: str
    reason: str = "create"
    composition: dict[str, dict[str, int | None]] = field(default_factory=dict)
    anchor: Point2 = Point2(0, 0)
    filters: dict[str, Any] = field(default_factory=dict)
    priority: str = "strategy"  # user > safety > tactical > strategy
    pool_key: str = "default"
    share: int | None = None
    seq: int = 0

    def entry(self, type_ref: str) -> dict[str, int | None] | None:
        return self.composition.get(type_ref)

    def capacity(self, type_ref: str, current: int) -> int:
        e = self.entry(type_ref)
        if e is None:
            return 0
        target_value = e.get("target")
        max_value = e.get("max")
        target = target_value if target_value is not None else float("inf")
        max_ = max_value if max_value is not None else float("inf")
        cap = min(target, max_)
        if cap == float("inf"):
            return 10**9
        return max(0, int(cap) - current)


@dataclass(slots=True)
class AllocationResult:
    assignments: dict[str, list[str]] = field(default_factory=dict)  # group_id -> unit ids
    gaps: dict[str, dict[str, int]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    failed_split: bool = False

    def for_group(self, group_id: str) -> list[str]:
        return self.assignments.get(group_id, [])


_PRIORITY_ORDER = {"user": 0, "safety": 1, "tactical": 2, "strategy": 3}


def _request_order(requests: list[AllocationRequest]) -> list[AllocationRequest]:
    return sorted(requests, key=lambda r: (_PRIORITY_ORDER.get(r.priority, 9), r.seq))


def _eligible(unit: Unit, req: AllocationRequest) -> bool:
    filters = req.filters or {}
    if filters.get("type_in") and unit.type_ref not in filters["type_in"]:
        return False
    if filters.get("exclude_types") and unit.type_ref in filters["exclude_types"]:
        return False
    if filters.get("regions"):
        region = None
        if isinstance(unit.data, dict):
            region = unit.data.get("region")
        if region not in filters["regions"]:
            return False
    return True


def _take_nearest(
    pool: list[Unit],
    anchor: Point2,
    n: int,
) -> tuple[list[Unit], list[Unit]]:
    """Take up to n nearest units; deterministic tie-break by unit id."""
    ordered = sorted(pool, key=lambda u: (anchor.distance(u.pos), u.id))
    taken = ordered[:n]
    remaining = ordered[n:]
    return taken, remaining


class TaskAllocator:
    """Two-phase allocation for Group create/refill/split (spec-006)."""

    def allocate(
        self,
        candidates: Iterable[Unit],
        requests: list[AllocationRequest],
    ) -> AllocationResult:
        # Sort candidates once by id for global determinism.
        units = sorted(candidates, key=lambda u: u.id)
        result = AllocationResult(assignments={r.group_id: [] for r in requests})
        # Per-type independent solve.
        type_refs = sorted({u.type_ref for u in units} | {t for r in requests for t in r.composition})
        remaining_units = list(units)
        for type_ref in type_refs:
            type_units = [u for u in remaining_units if u.type_ref == type_ref]
            reqs = [r for r in requests if r.entry(type_ref) is not None]
            if not reqs or not type_units:
                continue
            self._solve_type(type_ref, type_units, reqs, result)
            # Remove allocated units from global remaining for later types (shouldn't overlap).
            allocated_ids = {uid for group_ids in result.assignments.values() for uid in group_ids}
            remaining_units = [u for u in remaining_units if u.id not in allocated_ids]

        # Gaps.
        for r in requests:
            gaps = {}
            for type_ref, entry in r.composition.items():
                min_ = entry.get("min") or 0
                count = sum(
                    1
                    for uid in result.assignments.get(r.group_id, [])
                    if next((u for u in units if u.id == uid), Unit(uid, "", Point2(0, 0))).type_ref == type_ref
                )
                if count < min_:
                    gaps[type_ref] = min_ - count
            if gaps:
                result.gaps[r.group_id] = gaps
        # Split failure: any child with reason split_child below any min.
        for r in requests:
            if r.reason == "split_child":
                gaps = result.gaps.get(r.group_id, {})
                if gaps:
                    result.failed_split = True
        return result

    def _solve_type(
        self,
        type_ref: str,
        units: list[Unit],
        requests: list[AllocationRequest],
        result: AllocationResult,
    ) -> None:
        order = _request_order(requests)
        current = {r.group_id: 0 for r in requests}
        # Determine exclusive/shared per unit.
        eligible_map: dict[str, list[AllocationRequest]] = {u.id: [] for u in units}
        for u in units:
            for r in order:
                if _eligible(u, r):
                    eligible_map[u.id].append(r)

        def is_exclusive(u: Unit) -> bool:
            return len(eligible_map[u.id]) == 1

        exclusive = [u for u in units if is_exclusive(u)]
        shared = [u for u in units if not is_exclusive(u)]

        def remove_from_pools(unit_ids: set[str]) -> None:
            nonlocal exclusive, shared
            exclusive = [u for u in exclusive if u.id not in unit_ids]
            shared = [u for u in shared if u.id not in unit_ids]

        # Phase 1: min.
        for r in order:
            entry = r.entry(type_ref)
            min_ = entry.get("min") or 0 if entry else 0
            need = min_ - current[r.group_id]
            if need <= 0:
                continue
            taken: list[Unit] = []
            # exclusive first
            ex_pool = [u for u in exclusive if r in eligible_map[u.id]]
            t, ex_pool = _take_nearest(ex_pool, r.anchor, need)
            taken.extend(t)
            need -= len(t)
            exclusive = [u for u in exclusive if u.id not in {x.id for x in taken}]
            if need > 0:
                sh_pool = [u for u in shared if r in eligible_map[u.id]]
                t, sh_pool = _take_nearest(sh_pool, r.anchor, need)
                taken.extend(t)
                need -= len(t)
                shared = [u for u in shared if u.id not in {x.id for x in taken}]
            self._assign(result, r.group_id, taken, current)
            remove_from_pools({u.id for u in taken})

        # Remaining exclusive units go directly to their sole requester up to target.
        for r in order:
            entry = r.entry(type_ref)
            if entry is None:
                continue
            target_value = entry.get("target")
            max_value = entry.get("max")
            target = target_value if target_value is not None else float("inf")
            max_ = max_value if max_value is not None else float("inf")
            cap = min(target, max_)
            if cap == float("inf"):
                cap = 10**9
            need = max(0, int(cap) - current[r.group_id])
            if need <= 0:
                continue
            ex_pool = [u for u in exclusive if r in eligible_map[u.id]]
            taken, _ = _take_nearest(ex_pool, r.anchor, need)
            self._assign(result, r.group_id, taken, current)
            remove_from_pools({u.id for u in taken})

        # Phase 2: shared by share weights.
        self._phase2_shared(type_ref, shared, requests, current, result)

    def _phase2_shared(
        self,
        type_ref: str,
        shared: list[Unit],
        requests: list[AllocationRequest],
        current: dict[str, int],
        result: AllocationResult,
    ) -> None:
        # Group by pool_key.
        pools: dict[str, list[AllocationRequest]] = {}
        for r in requests:
            if r.entry(type_ref) is not None:
                pools.setdefault(r.pool_key, []).append(r)

        for _pool_key, reqs in pools.items():
            # A unit may only be assigned once per frame: earlier phases and earlier pools are
            # already recorded in result.assignments, so they must not reappear in a later pool.
            assigned_ids = {uid for group_ids in result.assignments.values() for uid in group_ids}
            available = [u for u in shared if u.id not in assigned_ids and any(_eligible(u, r) for r in reqs)]
            # Participants with remaining capacity.
            participants = [r for r in reqs if r.capacity(type_ref, current[r.group_id]) > 0]
            if not participants or not available:
                continue

            # Normalize shares and warnings.
            declared = [(r, r.share) for r in participants if r.share is not None]
            undeclared = [r for r in participants if r.share is None]
            sum_declared = sum(s for _, s in declared)
            warnings = result.warnings
            weights: dict[str, float] = {}
            if declared and undeclared:
                warnings.append("ALLOCATION_IMPLICIT_EQUAL_SPLIT")
                if sum_declared >= 100:
                    weights = {r.group_id: float(s) for r, s in declared}
                    for r in undeclared:
                        weights[r.group_id] = 0.0
                else:
                    rem = 100 - sum_declared
                    per = rem / len(undeclared)
                    weights = {r.group_id: float(s) for r, s in declared}
                    for r in undeclared:
                        weights[r.group_id] = float(per)
            elif not declared:
                warnings.append("ALLOCATION_IMPLICIT_EQUAL_SPLIT")
                weights = {r.group_id: 100.0 / len(participants) for r in participants}
            else:
                weights = {r.group_id: float(s) for r, s in declared}
                total = sum(weights.values())
                if total > 100:
                    warnings.append("ALLOCATION_OVERCOMMIT")
                    weights = {g: w * 100.0 / total for g, w in weights.items()}
                elif total < 100:
                    # Under-commit: leave remainder in free pool.
                    pass

            # Under-commit: only when EVERY participant declared a share and the total is
            # below 100.  A mixed declaration is implicitly filled to 100 by the equal-split
            # branch above, so truncating there would turn a legitimate 30/70 split into
            # 30/0.  The quota counts units, so a 30/30 policy on 10 units assigns 3/3 and
            # leaves 4 in the free pool (A4).
            undercommit = False
            weight_total = sum(weights.values())
            if declared and not undeclared and weight_total < 100:
                undercommit = True
                warnings.append("ALLOCATION_UNDERCOMMIT")

            # Largest remainder allocation.
            available_ids = {u.id for u in available}
            budget = int(round(len(available_ids) * weight_total / 100.0)) if undercommit else len(available_ids)
            allocated_total = 0
            while available_ids and allocated_total < budget:
                before = len(available_ids)
                active = [r for r in participants if r.capacity(type_ref, current[r.group_id]) > 0]
                if not active:
                    break
                n = min(len(available_ids), budget - allocated_total)
                raw = {r.group_id: n * weights.get(r.group_id, 0) / 100.0 for r in active}
                base = {g: int(raw[g]) for g in raw}
                remainder = {g: raw[g] - base[g] for g in raw}
                # Allocate base units to each request (nearest to its anchor).
                allocated_any = False
                for r in active:
                    cap = r.capacity(type_ref, current[r.group_id])
                    take = min(base[r.group_id], cap, len(available_ids), budget - allocated_total)
                    if take > 0:
                        pool = [u for u in available if u.id in available_ids and _eligible(u, r)]
                        pool_sorted = sorted(pool, key=lambda u: (r.anchor.distance(u.pos), u.id))
                        taken = pool_sorted[:take]
                        ids = {u.id for u in taken}
                        self._assign(result, r.group_id, taken, current)
                        available_ids -= ids
                        allocated_total += len(taken)
                        allocated_any = True
                # Distribute remainders one by one.
                rem_order = sorted(
                    active, key=lambda r: (-remainder[r.group_id], _PRIORITY_ORDER.get(r.priority, 9), r.seq)
                )
                for r in rem_order:
                    if not available_ids or allocated_total >= budget:
                        break
                    cap = r.capacity(type_ref, current[r.group_id])
                    if cap <= 0:
                        continue
                    pool = [u for u in available if u.id in available_ids and _eligible(u, r)]
                    if not pool:
                        continue
                    pool_sorted = sorted(pool, key=lambda u: (r.anchor.distance(u.pos), u.id))
                    taken = pool_sorted[:1]
                    self._assign(result, r.group_id, taken, current)
                    available_ids -= {u.id for u in taken}
                    allocated_total += 1
                    allocated_any = True
                # Defensive progress check: if a future branch neither allocates nor shrinks
                # the pool, this loop must end rather than hang a live frame.
                if not allocated_any or len(available_ids) == before:
                    break

    def _assign(self, result: AllocationResult, group_id: str, units: list[Unit], current: dict[str, int]) -> None:
        for u in units:
            result.assignments.setdefault(group_id, []).append(u.id)
            current[group_id] = current.get(group_id, 0) + 1
