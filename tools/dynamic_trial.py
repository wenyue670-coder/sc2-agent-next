"""Operational comparison of two decision sources with the same event and risk controls."""

from typing import Any

from planning.arbitration import resolve, trigger
from planning.campaign import recommend
from planning.horizon import skip_reason
from tools.contact_trial import PlanTrial


class DynamicTrial:
    def __init__(self, tactics: bool = False) -> None:
        self.tactics = PlanTrial() if tactics else None
        self.previous: dict[str, Any] = {}
        self.reviews = 0
        self.handled: set[int] = set()
        self.ordinary_calls = 0

    def rebuild(self, m: Any, b: dict[str, Any], r: dict[str, Any]) -> None:
        self.handled.add(r["id"])
        before = m.calls
        use = self.tactics is None and m.case == "campaign" and before < 5
        m.log(
            "recovery_review",
            report=r,
            army=b["marines"] + b["marauders"],
            workers=b["workers"],
            counter=b["counter"],
            bars=b["bars"],
            minerals=b["minerals"],
            gas=b["gas"],
            sample=b["now"],
        )
        result = m.post("campaign/arbitrate?recover=true" + ("" if use else "&use_model=false"))
        asked = m.calls > before
        confirmed = m.post("campaign/apply", ticket=result["ticket"]) if result.get("status") == "preview" else {}
        order = confirmed.get("response") or {}
        selected = order.get("mode")
        m.log(
            "recovery_decision",
            episode=r["id"],
            n=m.calls if asked else None,
            rule=r["rule"],
            live_rule=result.get("live_rule"),
            suggested=result.get("suggested"),
            selected=selected,
            source=result.get("arbitration", "stale"),
            status=confirmed.get("status", result.get("status")),
            model_used=bool(asked and selected and result.get("arbitration") == "model"),
            differs=bool(selected and selected != result.get("live_rule")),
            wait=round(m.now - b["now"], 2),
        )

    def tick(self, m: Any, state: dict[str, Any]) -> None:
        b = state.get("campaign") or {}
        until = m.pipeline.config.game_seconds
        r = b.get("recovery")
        if r and r["open"] and r["id"] not in self.handled and (not until or m.now < until - 42):
            self.rebuild(m, b, r)
            return
        if self.tactics and self.tactics.request(m, b):
            return
        if self.reviews >= 9 or (until and m.now >= until - 55):
            return
        cause = trigger(b, self.previous)
        if not cause:
            return
        self.reviews += 1
        self.previous = b
        skip = skip_reason(b, cause)
        if m.case == "local" or self.tactics:
            skip = "control"
        elif m.calls >= 5 and not skip:
            skip = "budget"
        elif not skip and (self.ordinary_calls >= 2 or r):
            skip = "reserve_for_recovery"
        use = not skip
        before = m.calls
        rule = list(recommend(b)[:2])
        m.log(
            "review",
            window=self.reviews,
            cause=cause,
            skip_model=skip,
            after_guards=list(resolve(b, None, "rules")[0][:2]),
            rate=b.get("rate"),
            remaining=b.get("remaining"),
            surplus=b.get("surplus_seconds"),
            declining=b.get("declining"),
            sample=b["now"],
            pressure=b.get("pressure"),
            formation=b.get("formation"),
            losses=b["losses"],
            minerals=b["minerals"],
            counter=b["counter"],
            active=b["plan"],
            rule=rule,
        )
        r = m.post("campaign/arbitrate" if use else "campaign/arbitrate?use_model=false")
        asked = m.calls > before
        self.ordinary_calls += int(asked)
        status = r.get("status")
        plan = None
        if status == "preview":
            applied = m.post("campaign/apply", ticket=r["ticket"])
            status = "applied" if applied.get("ok") else "stale"
            plan = applied.get("plan")
        elif status == "keep":
            plan = b["plan"]
        if status not in {"applied", "keep"}:
            # A defense, user change or expired receipt must not be auto-confirmed.
            self.previous = {**b, "now": m.now - 33}
        else:
            self.previous = {**b, "now": m.now}
        reason = r.get("arbitration", "stale")
        chosen = [plan["route"], plan["economy"]] if plan else None
        m.log(
            "decision",
            window=self.reviews,
            cause=cause,
            sample=b["now"],
            n=m.calls if asked else None,
            rule=rule,
            live_rule=r.get("live_rule"),
            model_choice=r.get("suggested"),
            selected=chosen,
            arbitration=reason,
            source=r.get("source"),
            differs=bool(chosen and chosen != rule),
            model_used=bool(asked and reason == "model" and chosen),
            status=status,
            fallback=reason if asked and reason != "model" and chosen else None,
            active=plan,
        )
