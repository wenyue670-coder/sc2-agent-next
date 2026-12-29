"""Reload state snapshot: copy the mutable runtime tables and restore them in place (T13).

Only ``FlowReloader`` is expected to use this.  A reload can change five mutable tables:
``executor.strategies``, ``groups.groups`` and the pool's three ownership maps.  Units are
frozen ``UnitInstance`` objects that carry a read-only ``MappingProxyType`` production map,
so a deep copy of the whole pool would fail; the snapshot shares unit references and copies
only the dictionary containers.  ``restore`` writes through ``clear``/``update`` so the live
objects and the outer dictionaries keep their identity (callers hold references to them).
"""

from __future__ import annotations

import copy

from game.state import UnitInstance

from .executor import FlowRuntimeExecutor
from .group_manager import GroupManager, GroupState
from .strategy_state import StrategyRuntimeState


class ReloadSnapshot:
    """Mutable reload state captured before an apply; :meth:`restore` is repeatable."""

    def __init__(
        self,
        *,
        strategies: dict[str, StrategyRuntimeState],
        groups: dict[str, GroupState],
        free: dict[str, UnitInstance],
        user_leased: dict[str, UnitInstance],
        flow_leased: dict[str, dict[str, UnitInstance]],
    ) -> None:
        self._strategies = strategies
        self._groups = groups
        self._free = free
        self._user_leased = user_leased
        self._flow_leased = flow_leased

    @classmethod
    def capture(cls, groups: GroupManager, executor: FlowRuntimeExecutor) -> ReloadSnapshot:
        pool = groups.pool
        return cls(
            # Records carry mutable runtime state (dicts/sets); copy them so later live edits
            # cannot leak into the snapshot.
            strategies=copy.deepcopy(executor.strategies),
            groups=copy.deepcopy(groups.groups),
            # Frozen UnitInstance objects are shared by reference; only containers are copied,
            # including every nested group bucket (copying just the outer map would alias it).
            free=dict(pool.free),
            user_leased=dict(pool.user_leased),
            flow_leased={group_id: dict(bucket) for group_id, bucket in pool.flow_leased.items()},
        )

    def restore(self, groups: GroupManager, executor: FlowRuntimeExecutor) -> None:
        """Put the five tables back without replacing the live objects or outer dicts."""
        pool = groups.pool
        # Fresh copies on every restore keep the snapshot itself reusable: live code may
        # mutate the restored records/tables afterwards, and a second restore must still
        # produce the captured state.
        strategies = copy.deepcopy(self._strategies)
        group_states = copy.deepcopy(self._groups)
        executor.strategies.clear()
        executor.strategies.update(strategies)
        groups.groups.clear()
        groups.groups.update(group_states)
        pool.free.clear()
        pool.free.update(dict(self._free))
        pool.user_leased.clear()
        pool.user_leased.update(dict(self._user_leased))
        pool.flow_leased.clear()
        pool.flow_leased.update({group_id: dict(bucket) for group_id, bucket in self._flow_leased.items()})
