"""Unit ownership pool: free / user_leased / flow_leased (ADR-0006)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from game.state import UnitInstance


@dataclass(slots=True)
class UnitPool:
    """Three-state ownership pool.

    A unit can be free, user_leased, or flow_leased (by one group).
    """

    free: dict[str, UnitInstance] = field(default_factory=dict)
    user_leased: dict[str, UnitInstance] = field(default_factory=dict)
    flow_leased: dict[str, dict[str, UnitInstance]] = field(default_factory=dict)  # group_id -> units

    def sync_from_state(self, state_units: Iterable[UnitInstance]) -> None:
        """Track our own units only; keep every live entry on this frame's snapshot.

        ``state_units`` is every visible unit, not a pre-filtered friendly list: a unit that
        changed owner (enemy / neutral, e.g. via mind control or a mis-attributed snapshot)
        must leave the pool like a dead one. Survivors keep their pool and membership but are
        replaced with the current ``UnitInstance`` (frozen; never mutate the old value), so a
        unit that moved, got hurt, changed type or gained orders does not stay stale.
        """
        own_by_ref = {u.unit_ref: u for u in state_units if u.owner == 0}
        for pool in (self.free, self.user_leased):
            for uid in list(pool):
                if uid in own_by_ref:
                    pool[uid] = own_by_ref[uid]
                else:
                    del pool[uid]
        for gid in list(self.flow_leased):
            group = self.flow_leased[gid]
            for uid in list(group):
                if uid in own_by_ref:
                    group[uid] = own_by_ref[uid]
                else:
                    del group[uid]
            if not group:
                del self.flow_leased[gid]
        for unit_ref, unit in own_by_ref.items():
            if (
                unit_ref not in self.free
                and unit_ref not in self.user_leased
                and not any(unit_ref in g for g in self.flow_leased.values())
            ):
                self.free[unit_ref] = unit

    def known_refs(self) -> set[str]:
        """Every unit the pool still tracks: free + user_leased + flow_leased."""
        refs = set(self.free) | set(self.user_leased)
        for group in self.flow_leased.values():
            refs.update(group)
        return refs

    def free_units(self) -> list[UnitInstance]:
        return list(self.free.values())

    def lease(self, group_id: str, units: Iterable[UnitInstance]) -> int:
        """Lease free own units; validate the whole batch before touching any pool."""
        batch = list(units)
        foreign = [u.unit_ref for u in batch if u.owner != 0]
        if foreign:
            raise ValueError(f"cannot lease non-own units into group {group_id!r}: {foreign}")
        count = 0
        for u in batch:
            if u.unit_ref not in self.free:
                continue
            del self.free[u.unit_ref]
            self.flow_leased.setdefault(group_id, {})[u.unit_ref] = u
            count += 1
        return count

    def release(self, group_id: str, unit_refs: Iterable[str] | None = None) -> int:
        group = self.flow_leased.get(group_id, {})
        ids = list(unit_refs) if unit_refs is not None else list(group.keys())
        count = 0
        for uid in ids:
            if uid in group:
                u = group.pop(uid)
                self.free[uid] = u
                count += 1
        if not group and group_id in self.flow_leased:
            del self.flow_leased[group_id]
        return count

    def transfer(self, from_group: str, to_group: str, unit_refs: Iterable[str]) -> int:
        """Move leased units directly between flow groups without returning to free."""
        source = self.flow_leased.get(from_group, {})
        target = self.flow_leased.setdefault(to_group, {})
        count = 0
        for uid in list(unit_refs):
            if uid in source:
                target[uid] = source.pop(uid)
                count += 1
        if not source and from_group in self.flow_leased:
            del self.flow_leased[from_group]
        return count

    def user_takeover(self, unit_ref: str) -> bool:
        """Move a unit from any pool into user_leased."""
        if unit_ref in self.free:
            u = self.free.pop(unit_ref)
            self.user_leased[unit_ref] = u
            return True
        for _gid, group in self.flow_leased.items():
            if unit_ref in group:
                u = group.pop(unit_ref)
                self.user_leased[unit_ref] = u
                return True
        return False

    def return_user_to_free(self, unit_ref: str) -> UnitInstance | None:
        """Return a user-taken unit to the free pool so flow can re-lease it."""
        u = self.user_leased.pop(unit_ref, None)
        if u is not None:
            self.free[unit_ref] = u
        return u

    def group_units(self, group_id: str) -> list[UnitInstance]:
        return list(self.flow_leased.get(group_id, {}).values())
