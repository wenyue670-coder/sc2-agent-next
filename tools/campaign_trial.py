"""Paired campaign trials. Both policies sample and execute at the same game-clock windows."""

from typing import Any

from planning.campaign import recommend


class CampaignTrial:
    def __init__(self) -> None:
        self.windows = [100, 225, 345, 465, 580]
        self.waiting: dict[str, Any] | None = None

    def tick(self, m: Any, state: dict[str, Any]) -> None:
        b = state.get("campaign") or {}
        now = m.now
        local = m.case == "local"
        if self.waiting is None:
            limit = m.pipeline.config.game_seconds
            if not self.windows or now < self.windows[0] or (limit is not None and now >= limit - 70):
                return
            if not b.get("available"):
                if now - self.windows[0] > 60:
                    m.log("missed", window=self.windows.pop(0), reason="unavailable")
                return
            window = self.windows.pop(0)
            rule = list(recommend(b)[:2])
            m.log("review", window=window, sample=b["now"], rule=rule, counter=b["counter"], active=b["plan"])
            result = m.post("campaign/local" if local else "campaign/preview")
            self.waiting = dict(
                window=window,
                start=b["now"],
                rule=rule,
                answer=result,
                prior=b.get("plan"),
                generation=b["generation"],
                counter=b["counter"],
            )
            return
        review = self.waiting
        # No sleeping on the game thread. Keep playing until the shared execution time.
        if now - review["start"] < 42:
            return
        self.waiting = None
        result = review["answer"]
        prior = review["prior"] or {}
        proposed = [result.get("route") or prior.get("route"), result.get("economy") or prior.get("economy")]
        live_rule = list(recommend(b)[:2]) if b.get("available") else None
        status = result.get("reason") or result.get("status")
        accepted = False
        if status == "preview":
            applied = m.post("campaign/apply", ticket=result["ticket"])
            accepted = bool(applied.get("ok"))
            status = "applied" if accepted else "stale"
        elif status == "keep":
            accepted = bool(
                prior
                and b.get("available")
                and b["generation"] == review["generation"]
                and b["counter"] == review["counter"]
                and now - review["start"] <= 50
            )
            status = "keep" if accepted else "stale"
            applied = {"plan": b.get("plan")}
        else:
            applied = {}
        fallback = None
        if not accepted and live_rule:
            fallback = m.post("campaign/local")
            if fallback.get("status") == "preview":
                applied = m.post("campaign/apply", ticket=fallback["ticket"])
            elif fallback.get("status") == "keep":
                applied = {"plan": b.get("plan")}
        plan = applied.get("plan") or b.get("plan")
        m.log(
            "decision",
            window=review["window"],
            sample=review["start"],
            n=None if local else m.calls,
            rule=review["rule"],
            live_rule=live_rule,
            selected=proposed if accepted else None,
            differs=accepted and proposed != review["rule"],
            status=status,
            fallback=fallback.get("status") if fallback else None,
            active=plan,
        )
