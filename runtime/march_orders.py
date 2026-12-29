"""Keep an active army on the selected leg without disturbing combat or manual orders."""

from dataclasses import replace
from math import hypot
from typing import Any

from game import GameState, Point2, UnitInstance
from game.events import Intent

from .engagement import INFANTRY

# Only automatic positional orders. Dodges, casts and direct shots must remain interruptible.
MARCH = {
    "flow",
    "contact_attack",
    "contact_flank",
    "contact_relief",
    "contact_rally",
    "contact_regroup",
    "contact_screen",
    "contact_guard",
    "contact_reserve",
    "contact_release",
    "contact_fallback",
}


def matches(u: UnitInstance, kind: str, goal: Point2) -> bool:
    if not u.orders:
        return False
    o = u.orders[0]
    p = o.get("target_point")
    return bool(
        p and kind.upper() in str(o.get("ability", "")).upper() and hypot(p["x"] - goal.x, p["y"] - goal.y) < 0.45
    )


def finalize(p: Any, w: GameState, s: Any, intents: list[Intent]) -> list[Intent]:
    b = s.variables.get("_battle", {})
    op = b.get("operation", {})
    d = b.get("decision", {})
    cmd = d.get("command")
    now = w.game_time
    if not cmd or op.get("now") != now or d.get("time") != now or op.get("revision") != p.control.revision:
        return intents
    if not p.config.macro_enabled or not s.variables.get("_arsenal"):
        return intents
    gid = next((slot.get("bound_group_id") for slot in s.ir.group_slots if slot["name"] == "main"), None)
    if gid not in p.groups.groups or p.groups.get(gid).status != "active":
        return intents
    members = {u.unit_ref for u in p.pool.group_units(gid)} - set(p.pool.user_leased)
    members.difference_update(s.variables.get("_field", {}).get("diverted", ()))
    mobile = members - set(b.get("reserve_refs", ()))
    mode = cmd["mode"]
    committed = mode in {"flank", "switch", "continue", "assemble"}
    goal = Point2(*d["target"])
    own = {
        u.unit_ref: u for u in w.units if u.unit_ref in members and u.type_ref in INFANTRY and u.hp > 0 and u.owner == 0
    }
    prior = op.get("march", {})
    history = op["march"] = {r: t for r, t in prior.items() if r in own and 0 <= now - t[0] < 4.1}
    output = []
    suppressed = 0
    busy = {ref for i in intents for ref in i.unit_refs}
    for i in intents:
        if (
            i.reason not in MARCH
            or i.kind not in ("attack", "move")
            or not isinstance(i.target, Point2)
            or not i.unit_refs
        ):
            output.append(i)
            continue
        keep = []
        for ref in i.unit_refs:
            u = own.get(ref)
            if not u:
                keep.append(ref)
                continue
            prev = history.get(ref)
            # Only suppress when the native order is still present. An interrupted order must be repairable.
            if (
                prev
                and prev[1] == i.kind
                and prev[2] == list(i.target)
                and prev[3] == mode
                and matches(u, i.kind, i.target)
            ):
                suppressed += 1
                continue
            keep.append(ref)
            history[ref] = (now, i.kind, list(i.target), mode)
        if keep:
            output.append(i if tuple(keep) == i.unit_refs else replace(i, unit_refs=tuple(keep)))
    if suppressed:
        cmd["retained"] = suppressed
    # Refresh an idle unit after a leg change even if the group action was deduplicated.
    if not committed or s.active_step_id != "attack" or d.get("local_enemy_power") or d.get("focus_ref"):
        return output
    escapes = s.variables.get("_micro", {}).get("escapes", {})
    idle: dict[str, list[str]] = {}
    for ref, u in own.items():
        last = history.get(ref)
        if (
            ref not in mobile
            or ref in busy
            or u.orders
            or u.pos.distance(goal) < 5
            or escapes.get(ref, 0) > now
            or last
            and now - last[0] < 1.25
        ):
            continue
        idle.setdefault(u.type_ref, []).append(ref)
        history[ref] = (now, "attack", list(goal), mode)
    for kind, refs in idle.items():
        output.append(Intent(kind="attack", unit_refs=tuple(refs), type_ref=kind, target=goal, reason="contact_attack"))
    if idle:
        cmd["rejoined"] = sum(map(len, idle.values()))
    return output
