"""Paired experiment. Hold economic and rebuilding choices local in both arms."""

from collections import Counter
from math import hypot
from typing import Any

from game import Point2
from planning.contingency import recommend
from runtime.battle_objectives import position_visible_now
from tools.command_trace import CommandTrace


class PlanTrial:
    def __init__(self) -> None:
        self.due = 145.0
        self.count = 0
        self.last_counter = ""
        self.last_route = ""
        self.last_time = 0.0
        self.last_losses = 0
        self.since = 0.0
        self.signature: tuple[Any, ...] = ()
        self.last_intel: tuple[Any, ...] = ()

    def ready(self, b: dict[str, Any]) -> bool:
        """Use the same open, informed decision windows in all five arms."""
        now = b.get("now", 0)
        if not b.get("available") or not b.get("species"):
            self.signature = ()
            return False
        a = b["arsenal"]
        key = (b["counter"], a["rule"], a["detection"], b["generation"])
        if key != self.signature:
            self.signature = key
            self.since = now
        # Let the immediate exchange settle. Avoid predictable expiry during inference.
        exchange = b.get("exchange") or {}
        if (
            now - self.since < 3
            or b.get("pressure")
            or exchange.get("attackers", 0) >= 1
            or exchange.get("firing", 0) >= 2
        ):
            return False
        until = (b.get("plan") or {}).get("until")
        if until and 0 < until - now <= 32:
            return False
        # An expiring sighting is a poor basis for a fresh 205-second plan.
        reports = b["sightings"]
        report = reports.get(b["counter"])
        return not (report and report.get("age", 0) > 34)

    def request(self, m: Any, b: dict[str, Any]) -> bool:
        arms = getattr(m, "combined_arms", "")
        if arms and not self.ready(b):
            return False
        if (
            not b.get("available")
            or self.count >= (6 if arms else 5)
            or (
                arms
                and self.count == 5
                and m.pipeline.config.game_seconds
                and m.now < m.pipeline.config.game_seconds - 178
            )
            or (m.pipeline.config.game_seconds and m.now >= m.pipeline.config.game_seconds - 48)
            or m.now < (110 if arms else 145)
        ):
            return False
        changed = b["counter"] not in {"UNKNOWN", self.last_counter} or b["losses"] > self.last_losses
        if arms:
            rule = b["arsenal"]["rule"]
            changed |= bool(b["species"] and (rule != self.last_route or tuple(b["species"]) != self.last_intel))
        if arms and self.count == 0:
            self.due = 110
        if m.now < self.due and (not changed or m.now - self.last_time < (68 if arms else 65)):
            return False
        self.count += 1
        self.last_counter = b["counter"]
        if arms:
            self.last_route = b["arsenal"]["rule"]
            self.last_intel = tuple(b["species"])
        self.last_time = m.now
        self.last_losses = b["losses"]
        self.due = m.now + (139 if arms else 135)
        ask = m.case == "campaign"
        clock = b["now"]
        before = m.calls
        m.log(
            "plan_review",
            window=self.count,
            rule=recommend(b),
            sample=clock,
            army=b["marines"] + b["marauders"],
            counter=b["counter"],
            prior=b.get("last_fight"),
            losses=b["losses"],
            sightings=b["sightings"],
            species=b.get("species", []),
        )
        result = m.post(
            "campaign/arbitrate?prepare=true" + ("&arms=true" if arms else "") + ("" if ask else "&use_model=false")
        )
        done = m.post("campaign/apply", ticket=result["ticket"]) if result.get("status") == "preview" else {}
        plan = done.get("contingency") or {}
        source = result.get("arbitration", "stale")
        if not plan:
            self.due = m.now + 35
        m.log(
            "plan_decision",
            window=self.count,
            sample=clock,
            status=done.get("status", result.get("status")),
            n=m.calls if m.calls > before else None,
            source=source,
            rejection=done.get("reason") or result.get("reason") or (None if plan else "not_applied"),
            proposed=result.get("suggested"),
            role=arms,
            plan=plan,
            model_used=bool(plan and source == "model" and m.calls > before),
            different=bool(plan and plan["mode"] != plan["local"]),
        )
        return True


class ContactTrace:
    def __init__(self) -> None:
        self.seen = -1.0
        self.recent: dict[str, dict[str, Any]] = {}
        self.march = CommandTrace()
        self.seq = 0
        self.watch: dict[str, Any] = {}

    def progress(self, m: Any, raw: Any, d: dict[str, Any]) -> None:
        event = d.get("route_event") if d.get("time") == m.now else None
        if event in {"flank", "switch", "continue", "sweep"} or d.get("reason") == "defend_home":
            self.watch.clear()
        if event in {"arrived", "sweep"} and d.get("target"):
            self.watch = dict(since=m.now, point=d["target"], seen={}, event=event)
        if not self.watch or not 0 <= m.now - self.watch["since"] < 20:
            return
        site = Point2(*self.watch["point"])
        seen = self.watch["seen"]
        for b in raw.buildings:
            point = b.placement.center
            if (
                b.owner <= 0
                or not point
                or b.hp <= 0
                or point.distance(site) > 14
                or not position_visible_now(raw, point)
            ):
                continue
            hp = b.hp + (b.combat.shields if b.combat else 0)
            prior = seen.get(b.building_ref)
            if prior is None or hp < prior:
                m.log(
                    "site_progress",
                    start=self.watch["since"],
                    event=self.watch["event"],
                    site=list(site),
                    ref=b.building_ref,
                    hp=hp,
                    previous=prior,
                )
                seen[b.building_ref] = hp

    def record(self, m: Any, i: Any) -> None:
        self.march.record(m, i)
        if not str(i.reason).startswith("contact_"):
            return
        self.seq += 1
        point = list(i.target) if hasattr(i.target, "x") else None
        s = m.pipeline.executor.strategies[m.pipeline.config.strategy_instance_id]
        plan = s.variables.get("_contingency", {})
        meta = dict(
            serial=self.seq,
            action=i.reason,
            plan=plan.get("id"),
            delta=bool(i.params.get("plan_delta")),
            point=point,
            target=None if point else i.target,
        )
        m.log(
            "micro_order",
            **meta,
            count=len(i.unit_refs),
            leased=sum(r in m.pipeline.pool.user_leased for r in i.unit_refs),
        )
        for r in i.unit_refs:
            self.recent[r] = dict(**meta, at=m.now)

    def observe(self, m: Any, raw: Any, current: Any, d: dict[str, Any]) -> None:
        if not current:
            return
        self.march.observe(m, raw, current, d)
        self.progress(m, raw, d)
        result = current.variables.get("_battle", {}).get("last_fight")
        if result and result["at"] > self.seen:
            self.seen = result["at"]
            m.log("exchange_result", **result_without_at(result))
        if d.get("time") == m.now and d.get("replanned"):
            m.log("flank_replan", **d["replanned"])
        if d.get("time") == m.now and d.get("turn_clearance"):
            m.log("turn_clearance", leg=d.get("leg"))
        if d.get("time") == m.now and (d.get("route_event") or d.get("hazard") or d.get("route_cancel")):
            m.log(
                "route",
                event=d.get("route_event"),
                cancel=d.get("route_cancel"),
                turn=d.get("turn", False),
                previous=d.get("previous_crossing"),
                hazard=d.get("hazard"),
                destination=d.get("destination"),
                target=d.get("target"),
                idle=d.get("sweep_idle"),
                reason=d.get("reason"),
            )
        if d.get("micro"):
            m.log("trigger", **d["micro"], exchange=d.get("exchange"), defense=d.get("reason") == "defend_home")
        if d.get("predicted_break") and current.active_step_id == "attack":
            m.log("critical", exchange=d["exchange"])
        self.recent = {r: s for r, s in self.recent.items() if m.now - s["at"] <= 1.5}
        if not self.recent:
            return
        confirmations: Counter[int] = Counter()
        for u in raw.units:
            ref = u.unit_ref
            record = self.recent.get(ref)
            if not record or record["at"] >= m.now or not u.orders or ref in m.pipeline.pool.user_leased:
                continue
            order = u.orders[0]
            ability = str(order.get("ability", "")).upper()
            expected = (
                "MOVE"
                if record["action"]
                in {
                    "contact_move",
                    "contact_spread",
                    "contact_dodge",
                    "contact_bypass",
                    "contact_disengage",
                    "contact_fallback",
                    "contact_flank",
                }
                else "ATTACK"
            )
            if expected not in ability:
                continue
            point = record["point"]
            pos = order.get("target_point")
            if point:
                if not pos or hypot(pos["x"] - point[0], pos["y"] - point[1]) > 0.4:
                    continue
            elif str(order.get("target_tag")) != record["target"]:
                continue
            confirmations[record["serial"]] += 1
            self.recent.pop(ref, None)
        if confirmations:
            m.log("micro_echo", confirmed=dict(confirmations))


def result_without_at(result: dict[str, Any]) -> dict[str, Any]:
    return {"start" if k == "at" else k: v for k, v in result.items()}
