"""Resolve the current flow slot, excluding manual takeovers and diverted units."""

from __future__ import annotations

from typing import Any


def action_units(p: Any, action: dict[str, Any]) -> list[str]:
    instance_id = action.get("instance_id")
    instance = p.executor.strategies.get(str(instance_id)) if instance_id is not None else None
    ir = instance.ir if instance is not None else p._ir
    diverted = (
        instance.variables.get("_field", {}).get("diverted", ())
        if instance and action.get("action") == "attack_move_to"
        else ()
    )
    for slot in ir.group_slots if ir else ():
        if slot.get("name") == action.get("slot"):
            gid = slot.get("bound_group_id")
            if gid and gid in p.groups.groups:
                return [
                    u.unit_ref
                    for u in p.pool.group_units(gid)
                    if u.type_ref == action.get("type_ref")
                    and u.unit_ref not in p.pool.user_leased
                    and u.unit_ref not in diverted
                ]
            break
    return []
