"""Transactional FlowAssembly reload (B4).

Reloading a live assembly is the place where "the player was told it worked" and "the
executor actually runs it" drifted apart: the old implementation deleted strategies before
it knew the replacement could be attached, and a single failure left the editor assembly
and the executor permanently out of sync (the pipeline then swallowed the exception and
never retried).

The reload is one transaction over every mutable phase:

1. snapshot: :class:`ReloadSnapshot` captures the five mutable tables;
2. compile + preflight: every binding group exists (recreated from the pool if it was
   released - which leases units) and is attachable; every instance is known to be
   attachable or reloadable;
3. apply: remove stale strategies, reload/attach, then bind any group whose lease was
   recreated.

A failure in ANY phase restores the snapshot through its single restore entry point and
reports the failure; the caller keeps the previous flow.  The snapshot is taken before the
compile callback and before ``ensure_group`` because both phases can mutate the tables.

It depends only on ``runtime`` and ``flow`` types; the core pipeline supplies the two
callbacks that know about its own configuration (how to compile, how to (re)create a group).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .executor import FlowRuntimeExecutor
from .group_manager import GroupManager
from .reload_snapshot import ReloadSnapshot


class FlowReloadError(RuntimeError):
    """The assembly could not be applied; nothing was changed."""


class FlowReloader:
    """Apply a FlowAssembly to a live executor/group table as one transaction."""

    def __init__(
        self,
        *,
        groups: GroupManager,
        executor: FlowRuntimeExecutor,
        compile_assembly: Callable[[Any], list[Any]],
        ensure_group: Callable[[str], None],
    ) -> None:
        self._groups = groups
        self._executor = executor
        self._compile_assembly = compile_assembly
        self._ensure_group = ensure_group

    def reload(self, assembly: Any) -> list[Any]:
        # Capture BEFORE compile/preflight: ensure_group creates/recreates groups and leases
        # units, so a failure anywhere below must be able to take those side effects back.
        snapshot = ReloadSnapshot.capture(self._groups, self._executor)
        try:
            new_irs = self._compile_assembly(assembly)
            instances = list(assembly.strategy_instances)
            if len(new_irs) != len(instances):
                raise FlowReloadError(f"compiled {len(new_irs)} IRs for {len(instances)} strategy instances")

            plan: dict[str, tuple[Any, list[str]]] = {}
            for instance, ir in zip(instances, new_irs, strict=True):
                bound = [gid for gid in instance.bindings.values() if gid]
                plan[instance.instance_id] = (ir, bound)

            # Phase 1: preflight.  Recreating a released group is allowed; binding to a group
            # that belongs to some other live strategy is not.
            for sid, (_ir, bound_gids) in plan.items():
                for gid in bound_gids:
                    self._ensure_group(gid)
                current = self._executor.strategies.get(sid)
                if current is None:
                    candidates = bound_gids
                else:
                    old_bound = {
                        str(slot.get("bound_group_id")) for slot in current.ir.group_slots if slot.get("bound_group_id")
                    }
                    candidates = [gid for gid in bound_gids if gid not in old_bound]
                for gid in candidates:
                    state = self._groups.get(gid)
                    if state.status not in {"ready", "paused"}:
                        raise FlowReloadError(f"strategy {sid!r} cannot bind group {gid!r} in status {state.status!r}")

            # Phase 2: apply.  Remove strategies that are no longer in the assembly.
            try:
                for sid in list(self._executor.strategies):
                    if sid in plan:
                        continue
                    for gid, state in self._groups.groups.items():
                        if state.bound_strategy_instance_id == sid:
                            self._groups.detach_strategy(gid)
                    del self._executor.strategies[sid]

                for sid, (ir, bound_gids) in plan.items():
                    if sid in self._executor.strategies:
                        self._executor.reload_strategy(sid, ir, bound_gids)
                    else:
                        self._executor.attach(sid, ir, bound_gids)
                    for gid in bound_gids:
                        state = self._groups.get(gid)
                        # A group whose lease was recreated has no owner yet even though the
                        # executor's old IR still lists it; bind it explicitly.
                        if state.bound_strategy_instance_id is None and state.status in {"ready", "paused"}:
                            self._groups.attach_strategy(gid, sid)
            except Exception as exc:  # noqa: BLE001 - wrap apply failures, then roll back below
                raise FlowReloadError(f"reload rolled back: {type(exc).__name__}: {exc}") from exc
        except Exception:
            # Single restore entry point (never replace the tables: external holders of the
            # outer dicts must keep pointing at the live ones).  Re-raise whatever the phase
            # raised, so CompileError/FlowReloadError type semantics survive.
            snapshot.restore(self._groups, self._executor)
            raise

        return new_irs
