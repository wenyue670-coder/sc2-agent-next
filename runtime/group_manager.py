"""Group lifecycle and state (spec-001)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from game.coordinates import Point2
from game.state import UnitInstance

from .allocator import AllocationRequest, TaskAllocator, Unit
from .unit_pool import UnitPool

VALID_STATUSES = {"forming", "ready", "active", "paused", "releasing", "released"}


@dataclass(slots=True)
class GroupState:
    group_id: str
    status: str = "forming"
    composition: dict[str, dict[str, int | None]] = field(default_factory=dict)
    unit_counts: dict[str, int] = field(default_factory=dict)
    leased_units: list[str] = field(default_factory=list)
    center: Point2 | None = None
    bound_strategy_instance_id: str | None = None
    replenish: dict[str, Any] = field(default_factory=dict)
    idle_since_game_time: float | None = None
    last_replenish_game_time: float | None = None

    def recompute(self, units: list[UnitInstance]) -> None:
        self.leased_units = [u.unit_ref for u in units]
        counts: dict[str, int] = {}
        pts: list[Point2] = []
        for u in units:
            counts[u.type_ref] = counts.get(u.type_ref, 0) + 1
            pts.append(u.pos)
        self.unit_counts = counts
        self.center = Point2(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts)) if pts else None

    def current_count(self, type_ref: str) -> int:
        return self.unit_counts.get(type_ref, 0)


class GroupManager:
    def __init__(self, pool: UnitPool):
        self.pool = pool
        self.groups: dict[str, GroupState] = {}

    def get(self, group_id: str) -> GroupState:
        try:
            return self.groups[group_id]
        except KeyError:
            raise KeyError(f"unknown group {group_id!r}") from None

    def _set_status(self, state: GroupState, status: str) -> None:
        if status not in VALID_STATUSES:
            raise ValueError(f"invalid group status {status!r}")
        state.status = status

    def create_group(
        self,
        group_id: str,
        composition: dict[str, dict[str, int | None]],
        units: list[UnitInstance],
        replenish: dict[str, Any] | None = None,
    ) -> GroupState:
        if group_id in self.groups:
            raise ValueError(f"group {group_id} already exists")
        state = GroupState(
            group_id=group_id,
            composition=composition,
            replenish=replenish or {"enabled": False, "check_every_seconds": 10.0},
        )
        self.pool.lease(group_id, units)
        state.recompute(units)
        self._set_status(state, "ready")
        self.groups[group_id] = state
        return state

    def _to_allocator_units(self, units: list[UnitInstance]) -> list[Unit]:
        return [Unit(id=u.unit_ref, type_ref=u.type_ref, pos=u.pos, data=u) for u in units]

    def create_group_from_pool(
        self,
        group_id: str,
        composition: dict[str, dict[str, int | None]],
        anchor: Point2 | None = None,
        replenish: dict[str, Any] | None = None,
        free_units: list[UnitInstance] | None = None,
    ) -> GroupState:
        """Create a group by allocating from the free pool using TaskAllocator."""
        if group_id in self.groups:
            raise ValueError(f"group {group_id} already exists")
        anchor = anchor if anchor is not None else Point2(0, 0)
        candidates = free_units if free_units is not None else self.pool.free_units()
        request = AllocationRequest(
            request_id=f"create-{group_id}",
            group_id=group_id,
            reason="create",
            composition=composition,
            anchor=anchor,
            priority="strategy",
            pool_key="default",
            share=100,
            seq=0,
        )
        result = TaskAllocator().allocate(self._to_allocator_units(candidates), [request])
        selected = [u for u in candidates if u.unit_ref in result.for_group(group_id)]
        return self.create_group(group_id, composition, selected, replenish=replenish)

    def refill_from_pool(
        self,
        group_id: str,
        anchor: Point2 | None = None,
        free_units: list[UnitInstance] | None = None,
    ) -> list[UnitInstance]:
        """Refill from the free pool using TaskAllocator (nearest anchor / share)."""
        state = self.get(group_id)
        anchor = anchor if anchor is not None else Point2(0, 0)
        if state.status == "released":
            return []
        candidates = free_units if free_units is not None else self.pool.free_units()
        # Count what the group REALLY holds right now, not the cached unit_counts view:
        # unit_counts is refreshed on group operations only, so a dead unit would otherwise
        # keep counting forever (B3 fixes the view, but refill must not depend on it).
        live_counts: dict[str, int] = {}
        for unit in self.pool.group_units(group_id):
            live_counts[unit.type_ref] = live_counts.get(unit.type_ref, 0) + 1
        # Build a request for the SHORTFALL only.  The allocator's `current` starts at 0
        # (it only sees the free candidates), so passing the absolute target every call made
        # each refill take another `target` units: target=3 refilled 3 -> 6 -> 9 -> 12.
        comp: dict[str, dict[str, int | None]] = {}
        for type_ref, entry in state.composition.items():
            current = live_counts.get(type_ref, 0)
            target = entry.get("target")
            if target is None:
                target = entry.get("min")
            if target is None:
                continue
            need = max(0, int(target) - current)
            if need <= 0:
                continue
            max_ = entry.get("max")
            max_need = max(0, int(max_) - current) if max_ is not None else need
            cap = min(need, max_need)
            if cap <= 0:
                continue
            comp[type_ref] = {"min": 0, "target": cap, "max": cap}
        if not comp:
            return []
        request = AllocationRequest(
            request_id=f"refill-{group_id}",
            group_id=group_id,
            reason="refill",
            composition=comp,
            anchor=anchor,
            priority="strategy",
            pool_key="default",
            share=100,
            seq=0,
        )
        result = TaskAllocator().allocate(self._to_allocator_units(candidates), [request])
        selected = [u for u in candidates if u.unit_ref in result.for_group(group_id)]
        if selected:
            self.pool.lease(group_id, selected)
            state.recompute(self.pool.group_units(group_id))
        return selected

    def refill(self, group_id: str, units: list[UnitInstance]) -> GroupState:
        state = self.get(group_id)
        if state.status == "released":
            raise ValueError(f"group {group_id} is released")
        self.pool.lease(group_id, units)
        state.recompute(self.pool.group_units(group_id))
        return state

    def auto_refill(
        self,
        group_id: str,
        game_time: float,
        free_units: Iterable[UnitInstance] | None = None,
    ) -> list[UnitInstance]:
        """Replenish any type below ``min`` up to ``target`` (min->target hysteresis)."""
        state = self.get(group_id)
        if state.status == "released":
            return []
        cfg = state.replenish or {}
        if not cfg.get("enabled", False):
            return []
        every = float(cfg.get("check_every_seconds", 10.0))
        if state.last_replenish_game_time is not None and game_time - state.last_replenish_game_time < every:
            return []
        state.last_replenish_game_time = game_time
        candidates = list(free_units if free_units is not None else self.pool.free_units())
        taken: list[UnitInstance] = []
        for type_ref, entry in state.composition.items():
            min_ = entry.get("min") or 0
            target = entry.get("target") or min_
            current = state.current_count(type_ref)
            if current >= min_:
                continue
            need = target - current
            if need <= 0:
                continue
            pool = sorted(
                (u for u in candidates if u.type_ref == type_ref and u.unit_ref in self.pool.free),
                key=lambda u: u.unit_ref,
            )
            chosen = pool[:need]
            if chosen:
                self.pool.lease(group_id, chosen)
                taken.extend(chosen)
                for u in chosen:
                    if u in candidates:
                        candidates.remove(u)
        if taken:
            state.recompute(self.pool.group_units(group_id))
        return taken

    def split_group(
        self,
        source_group_id: str,
        children: list[dict[str, Any]],
    ) -> list[GroupState]:
        """Atomic split: all children must satisfy their min, otherwise no change.

        The planning is delegated to TaskAllocator (A4): it understands min/target/max and
        shares, and reports gaps/failed_split.  The old per-child loop ignored ``max`` (a
        child with target=10,max=4 took all 10) and duplicated the allocator's min logic.
        """
        source = self.get(source_group_id)
        if source.status not in {"ready", "paused"}:
            raise ValueError(f"source group {source_group_id} must be ready or paused")
        source_units = self.pool.group_units(source_group_id)
        requests: list[AllocationRequest] = []
        for seq, child_spec in enumerate(children):
            child_id = child_spec["group_id"]
            if child_id in self.groups:
                raise ValueError(f"child group {child_id} already exists")
            requests.append(
                AllocationRequest(
                    request_id=f"split-{child_id}",
                    group_id=child_id,
                    reason="split_child",
                    composition=child_spec["composition"],
                    anchor=source.center if source.center is not None else Point2(0, 0),
                    seq=seq,
                )
            )
        candidates = [Unit(id=u.unit_ref, type_ref=u.type_ref, pos=u.pos) for u in source_units]
        result = TaskAllocator().allocate(candidates, requests)
        if result.failed_split:
            detail = "; ".join(f"{group_id} {gap}" for group_id, gap in result.gaps.items())
            raise ValueError(f"split failed: {detail}")
        by_ref = {u.unit_ref: u for u in source_units}
        created: list[GroupState] = []
        for child_spec, request in zip(children, requests, strict=True):
            child_units = [by_ref[ref] for ref in result.for_group(request.group_id) if ref in by_ref]
            self.pool.transfer(source_group_id, request.group_id, (u.unit_ref for u in child_units))
            state = GroupState(
                group_id=request.group_id,
                composition=child_spec["composition"],
                replenish=child_spec.get("replenish", {"enabled": False, "check_every_seconds": 10.0}),
            )
            state.recompute(child_units)
            self._set_status(state, "ready")
            self.groups[request.group_id] = state
            created.append(state)
        source.recompute(self.pool.group_units(source_group_id))
        return created

    def release(self, group_id: str) -> None:
        state = self.get(group_id)
        if state.status == "released":
            return
        # Cancel bound strategy first (spec-001 §5).
        if state.bound_strategy_instance_id is not None and state.status in {"active", "paused"}:
            self.detach_strategy(group_id)
        self._set_status(state, "releasing")
        self.pool.release(group_id)
        state.leased_units = []
        state.unit_counts = {}
        state.center = None
        state.bound_strategy_instance_id = None
        self._set_status(state, "released")

    def drop(self, group_id: str) -> None:
        """Remove a released group so a later reload can recreate it from the pool.

        A released group is terminal: ``attach_strategy`` refuses it and ``refill_from_pool``
        returns nothing, so keeping it forever made a failed strategy impossible to restart.
        """
        state = self.get(group_id)
        if state.status != "released":
            raise ValueError(f"group {group_id} must be released to be dropped (is {state.status})")
        self.pool.release(group_id)
        del self.groups[group_id]

    def refresh_views(self) -> None:
        """Recompute cached group views from the pool after a frame sync.

        ``leased_units``/``unit_counts`` were only recomputed on group operations, so dead
        units kept ``group_count`` non-zero forever and GROUP_EMPTY never fired.  Comparing
        refs caught membership changes, but a same-ref move, hit or type change still left
        ``center``/``unit_counts`` stale.  Recompute every live group each frame at this size
        (simple and correct; revisit caching only when the frame cost is measured).  Released
        groups stay terminal: their cached view was cleared on release and must not be
        restored here.
        """
        for group_id, state in self.groups.items():
            if state.status == "released":
                continue
            state.recompute(self.pool.group_units(group_id))

    def attach_strategy(self, group_id: str, strategy_instance_id: str) -> None:
        state = self.get(group_id)
        if state.status not in {"ready", "paused"}:
            raise ValueError(f"group {group_id} must be ready or paused to attach")
        if state.bound_strategy_instance_id is not None:
            raise ValueError(f"group {group_id} already bound to {state.bound_strategy_instance_id}")
        state.bound_strategy_instance_id = strategy_instance_id
        self._set_status(state, "active")

    def detach_strategy(self, group_id: str) -> None:
        state = self.get(group_id)
        if state.status not in {"active", "paused"}:
            raise ValueError(f"group {group_id} is not active/paused")
        state.bound_strategy_instance_id = None
        self._set_status(state, "ready")

    def pause(self, group_id: str) -> None:
        state = self.get(group_id)
        if state.status == "active":
            self._set_status(state, "paused")

    def resume(self, group_id: str) -> None:
        state = self.get(group_id)
        if state.status == "paused":
            self._set_status(state, "active")

    def user_takeover(self, group_id: str, unit_ref: str) -> bool:
        """Remove a unit from a group and mark it user_leased (G5)."""
        state = self.get(group_id)
        if state.status == "released":
            return False
        if unit_ref not in state.leased_units:
            return False
        if not self.pool.user_takeover(unit_ref):
            return False
        state.recompute(self.pool.group_units(group_id))
        return True

    def reengage_user_unit(self, group_id: str, unit_ref: str) -> bool:
        """Return a user-taken unit to its original active group after the player stops."""
        state = self.get(group_id)
        if state.status != "active":
            return False
        u = self.pool.return_user_to_free(unit_ref)
        if u is None:
            return False
        self.pool.lease(group_id, [u])
        state.recompute(self.pool.group_units(group_id))
        return True
