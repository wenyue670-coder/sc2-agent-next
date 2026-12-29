"""Read-only command trace for matched real-time strategy trials."""

from math import dist
from typing import Any


class CommandTrace:
    def __init__(self) -> None:
        self.positions: dict[str, list[float]] = {}
        self.last: dict[str, tuple[float, list[float], str]] = {}
        self.next_sample = 0.0
        self.phase: tuple[str, str] | None = None

    def record(self, m: Any, i: Any) -> None:
        if i.kind not in {"attack", "move"} or not hasattr(i.target, "x"):
            return
        if i.reason not in {
            "flow",
            "contact_attack",
            "contact_flank",
            "contact_disengage",
            "contact_relief",
            "contact_fallback",
            "contact_rally",
            "contact_regroup",
            "contact_screen",
            "contact_guard",
            "contact_reserve",
            "contact_release",
            "field_resume",
        }:
            return
        target = list(i.target)
        eligible = 0
        flipped = 0
        redirected = 0
        duplicate = 0
        for ref in i.unit_refs:
            pos = self.positions.get(ref)
            if not pos or ref in m.pipeline.pool.user_leased:
                continue
            eligible += 1
            old = self.last.get(ref)
            if old and 0 <= m.now - old[0] <= 4:
                q = old[1]
                gap = dist(q, target)
                if gap < 1 and old[2] == i.kind:
                    duplicate += 1
                if gap >= 18:
                    redirected += 1
                    a = dist(pos, q)
                    b = dist(pos, target)
                    if min(a, b) >= 6 and gap * gap >= a * a + b * b + a * b:
                        flipped += 1
            self.last[ref] = (m.now, target, i.kind)
        if eligible:
            m.log(
                "march",
                action=i.reason,
                verb=i.kind,
                target=target,
                units=eligible,
                redirect=redirected,
                reverse=flipped,
                duplicate=duplicate,
            )

    def observe(self, m: Any, raw: Any, strategy: Any, d: dict[str, Any]) -> None:
        if not strategy or d.get("time") != m.now:
            return
        gid = next((slot.get("bound_group_id") for slot in strategy.ir.group_slots if slot["name"] == "main"), None)
        group = m.pipeline.pool.group_units(gid) if gid in m.pipeline.groups.groups else ()
        battle = strategy.variables.get("_battle", {})
        held = set(battle.get("reserve_refs", ())) | set(m.pipeline.pool.user_leased)
        held.update(strategy.variables.get("_field", {}).get("diverted", ()))
        roster = {u.unit_ref for u in group if u.unit_ref not in held}
        self.positions = {
            u.unit_ref: list(u.pos)
            for u in raw.units
            if u.owner == 0 and u.hp > 0 and u.unit_ref in roster and u.type_ref in {"terran/marine", "terran/marauder"}
        }
        self.last = {r: v for r, v in self.last.items() if r in self.positions and 0 <= m.now - v[0] <= 4}
        mode = "defend" if battle.get("goal_kind") == "defend" else strategy.active_step_id
        arb = d.get("command") or {}
        key = (mode, arb.get("mode", ""))
        changed = self.phase != key
        if not changed and m.now < self.next_sample:
            return
        self.phase = key
        sample = m.now >= self.next_sample
        if sample:
            self.next_sample = m.now + 1
        positions = list(self.positions.values())
        n = len(positions)
        center = [sorted(q[k] for q in positions)[n // 2] for k in (0, 1)] if n else []
        m.log(
            "command",
            phase=mode,
            step=strategy.active_step_id,
            changed=changed,
            sample=sample,
            reason=d.get("reason"),
            target=d.get("target"),
            route=d.get("maneuver"),
            size=n,
            center=center,
            core=sum(dist(q, center) <= 12 for q in positions),
            far=sum(dist(q, center) > 22 for q in positions),
            meta=arb,
        )
