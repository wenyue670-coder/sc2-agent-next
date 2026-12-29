"""Creating/recreating the Group a live strategy instance is bound to (B3/B4).

This used to live inside ``LivePipeline`` as three methods.  It is extracted because the
pipeline had only two lines of module budget left and the logic is a self-contained
concern: a group that was released after a strategy failed is terminal, so a reload has
to drop it and rebuild it from the free pool before a strategy can attach again.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from flow.sustain_push import STRATEGY_ID
from game import Point2
from runtime.battle_decisions import MAX_ARMY_TARGET
from runtime.group_manager import GroupManager
from runtime.infantry_production import MAX_SUSTAIN_MARINES
from runtime.unit_pool import UnitPool

# Combat units a bound group is allowed to hold.  Keyed by race; unknown races fall back
# to the terran list (the same behaviour the pipeline had before extraction).
ARMED_TYPE_REFS: dict[str, list[str]] = {
    "terran": ["terran/marine", "terran/medivac", "terran/siege_tank", "terran/battlecruiser"],
    "protoss": ["protoss/zealot", "protoss/stalker", "protoss/immortal", "protoss/colossus", "protoss/carrier"],
    "zerg": ["zerg/zergling", "zerg/roach", "zerg/hydralisk", "zerg/mutalisk", "zerg/ultralisk"],
}


def army_type_refs(race: str) -> list[str]:
    return list(ARMED_TYPE_REFS.get(race, ARMED_TYPE_REFS["terran"]))


class GroupBinder:
    """Owns the "ensure this strategy has a usable group" part of the live pipeline."""

    def __init__(
        self,
        *,
        config: Any,
        groups: GroupManager,
        pool: UnitPool,
        editor: Any,
        anchor: Callable[[], Point2],
        type_refs: Callable[[str], list[str]] = army_type_refs,
    ) -> None:
        self._config = config
        self._groups = groups
        self._pool = pool
        self._editor = editor
        self._anchor = anchor
        self._type_refs = type_refs

    def _sustained_group(self, group_id: str) -> bool:
        return self._editor is not None and any(
            i.strategy_ref == STRATEGY_ID and i.bindings.get("main") == group_id
            for i in self._editor.assembly.strategy_instances
        )

    def _infantry_group(self, group_id: str) -> bool:
        return self._editor is not None and any(
            # Preserve an explicitly configured launch group when restarting it.
            i.strategy_ref in {"hold_ramp", "bio_push"}
            and i.strategy_ref != self._config.strategy_ref
            and i.bindings.get("main") == group_id
            for i in self._editor.assembly.strategy_instances
        )

    def composition_for(self, group_id: str) -> dict[str, dict[str, int | None]]:
        """Composition for a group that has to be (re)created.

        Prefer the group's own FlowAssembly spec (user-created groups); fall back to the
        launch configuration for the main group.  GroupManager speaks plain dicts.
        """
        spec = (
            next((group for group in self._editor.assembly.groups if group.group_id == group_id), None)
            if self._editor is not None
            else None
        )
        composition: dict[str, dict[str, int | None]] = {}
        if spec is not None:
            for type_ref, entry in spec.composition.items():
                if isinstance(entry, int):
                    composition[type_ref] = {"min": entry, "target": entry, "max": entry}
                else:
                    composition[type_ref] = {"min": entry.min, "target": entry.target, "max": entry.max}
        elif group_id == self._config.group_id:
            if self._sustained_group(group_id):
                # Keep capacity for the bounded adaptive infantry goals and queued recruits.
                return {
                    "terran/marine": {"min": 0, "target": MAX_SUSTAIN_MARINES, "max": MAX_SUSTAIN_MARINES},
                    "terran/marauder": {"min": 0, "target": 10, "max": 10},
                }
            if self._infantry_group(group_id) and self._config.race == "terran":
                return {
                    "terran/marine": {"min": 0, "target": MAX_ARMY_TARGET, "max": MAX_ARMY_TARGET},
                    "terran/medivac": {"min": 0, "target": 4, "max": 4},
                }
            composition[self._config.group_type_ref] = {
                "min": self._config.group_min,
                "target": self._config.group_target,
                "max": self._config.group_max,
            }
        return composition

    def ensure(self, group_id: str) -> None:
        """Create a missing group or recreate a released one, then fill it from the pool."""
        existing = self._groups.groups.get(group_id)
        if existing is not None and existing.status != "released":
            # A live switch from a worker rush must release its workers and allow later
            # recruits beyond the old eight-unit army target. The reload snapshot owns
            # rollback of these existing objects if the switch is rejected.
            if self._sustained_group(group_id) or self._infantry_group(group_id):
                desired = self.composition_for(group_id)
                if existing.composition != desired:
                    self._pool.release(
                        group_id, [u.unit_ref for u in self._pool.group_units(group_id) if u.type_ref not in desired]
                    )
                    existing.composition = desired
                    existing.recompute(self._pool.group_units(group_id))
            return
        if existing is not None:
            self._groups.drop(group_id)
        self._groups.create_group_from_pool(
            group_id,
            self.composition_for(group_id),
            anchor=self._anchor(),
            free_units=self._pool.free_units(),
        )
        group = self._groups.groups[group_id]
        # The bound combat group must also be allowed to hold army units; otherwise combat
        # strategies see an empty army group and never issue move/attack orders.
        if group_id == self._config.group_id:
            for type_ref in self._type_refs(self._config.race):
                group.composition.setdefault(type_ref, {"min": 0, "target": 8, "max": 20})
        self._groups.refill_from_pool(group_id, free_units=self._pool.free_units())

    def ensure_main(self, executor: Any, ir: Any, instance_id: str) -> None:
        """Per-frame upkeep for the launch-configured group + its strategy binding."""
        self.ensure(self._config.group_id)
        # Keep each infantry wave intact: fresh recruits wait behind the front and
        # join when survivors regroup. Otherwise global recruits hide front-line losses.
        current = executor.strategies.get(instance_id)
        underway = (
            self._sustained_group(self._config.group_id)
            and current is not None
            and current.status == "RUNNING"
            and current.active_step_id != "regroup"
        )
        if not underway:
            self._groups.refill_from_pool(self._config.group_id, free_units=self._pool.free_units())
        if instance_id not in executor.strategies:
            executor.attach(instance_id, ir, [self._config.group_id])
