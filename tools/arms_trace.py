"""Separate observed support effects from sent orders."""

from collections import Counter
from typing import Any

from runtime.engagement import INFANTRY
from runtime.support import MED, SIEGED, TANK
from runtime.threats import hazards


class ArmsTrace:
    def __init__(self) -> None:
        self.pending: dict[str, tuple[float, str, Any, float]] = {}
        self.seen: set[str] = set()
        self.next = 0.0
        self.units: dict[str, Any] = {}
        self.cc: dict[str, Any] = {}
        self.hazards: list[Any] = []
        self.escapes: dict[str, Any] = {}
        self.serial = 0
        self.policy: tuple[Any, ...] = ()

    def submitted(self, m: Any, i: Any) -> None:
        if i.reason == "contact_dodge":
            for r in i.unit_refs:
                zones = [z for z in self.hazards if r in self.units and self.units[r].pos.distance(z[1]) < z[2] + 0.6]
                if zones and r not in self.escapes:
                    self.serial += 1
                    self.escapes[r] = (self.serial, m.now, zones)
                    m.log("evade", serial=self.serial, zones=sorted({z[0] for z in zones}))
        if (i.params or {}).get("arms_delta"):
            a = m.pipeline.executor.strategies[m.pipeline.config.strategy_instance_id].variables["_arsenal"]
            m.log(
                "arms_delta",
                plan=a["plan_id"],
                route=a["route"],
                alternative=a["compared"],
                action=i.kind,
                unit=i.type_ref,
            )
        if (i.reason or "").startswith(("arms_", "escort_")):
            a = m.pipeline.executor.strategies[m.pipeline.config.strategy_instance_id].variables.get("_arsenal", {})
            m.log(
                "arms_order",
                action=i.reason,
                unit=i.type_ref,
                route=a.get("route"),
                rule=a.get("rule"),
                leased=sum(r in m.pipeline.pool.user_leased for r in i.unit_refs),
            )
            if (i.reason or "").startswith("escort_"):
                ref = i.unit_refs[0]
                before = 0.0
                if i.reason == "escort_heal" and i.target in self.units:
                    before = self.units[i.target].hp
                if i.reason in {"escort_scan", "escort_probe"} and ref in self.cc:
                    before = self.cc[ref].production.get("energy", 0)
                self.pending[ref] = (m.now, i.reason, i.target, before)

    def observe(self, m: Any, w: Any) -> None:
        s = m.pipeline.executor.strategies.get(m.pipeline.config.strategy_instance_id)
        a = s.variables.get("_arsenal", {}) if s else {}
        signature = tuple(a.get(k) for k in ("plan_id", "requested", "route", "rule", "guard"))
        if a and signature != self.policy:
            self.policy = signature
            m.log(
                "tech_execution",
                plan=a.get("plan_id"),
                requested=a.get("requested"),
                route=a["route"],
                rule=a["rule"],
                guard=a.get("guard"),
                tank=a["tank"],
                med=a["med"],
                target=a["targets"],
            )
        units = self.units = {u.unit_ref: u for u in w.units if u.owner == 0}
        self.cc = {b.building_ref: b for b in w.buildings if b.owner == 0}
        self.hazards = hazards(w)
        for r, (serial, at, zones) in list(self.escapes.items()):
            alive = units.get(r)
            clear = bool(alive and all(alive.pos.distance(p) > radius + 0.6 for _, p, radius in zones))
            if clear or not alive or m.now - at >= 1.5:
                m.log(
                    "evade_result",
                    serial=serial,
                    clear=clear and m.now - at <= 1.5,
                    alive=bool(alive),
                    after=round(m.now - at, 2),
                )
                del self.escapes[r]
        for ref, (t, reason, target, before) in list(self.pending.items()):
            if m.now <= t:
                continue
            u = units.get(ref)
            success = False
            if reason in {"escort_scan", "escort_probe"}:
                success = ref in self.cc and before - self.cc[ref].production.get("energy", 0) > 40
            elif u:
                if reason == "escort_heal":
                    success = target in units and before > 0 and units[target].hp > before
                elif reason == "escort_stim":
                    success = any("STIM" in s for s in u.flags)
                elif reason in {"escort_siege", "escort_predeploy", "escort_entrench"}:
                    success = u.type_ref in SIEGED
                elif reason == "escort_unsiege":
                    success = u.type_ref == TANK
                elif target is not None:
                    success = u.pos.distance(target) < 6
            if success:
                m.log("arms_effect", action=reason, after=round(m.now - t, 2))
            if success or m.now - t > 4:
                self.pending.pop(ref)
        for ref, u in units.items():
            if ref not in self.seen and u.type_ref in SIEGED | {MED, TANK}:
                self.seen.add(ref)
                m.log("support_ready", unit=MED if u.type_ref == MED else TANK)
        if m.now >= self.next:
            self.next = m.now + 5
            nearby = Counter()
            forces = Counter(u.type_ref for u in units.values())
            infantry = [u for u in units.values() if u.type_ref in INFANTRY]
            for u in units.values():
                if u.type_ref in SIEGED | {TANK, MED} and any(u.pos.distance(x.pos) < 10 for x in infantry):
                    nearby[MED if u.type_ref == MED else TANK] += 1
            m.log(
                "arms_sample",
                forces=dict(forces),
                nearby=dict(nearby),
                buildings=dict(Counter(b.type_ref for b in self.cc.values() if b.progress >= 1)),
                upgrades=sorted(w.upgrades),
            )
