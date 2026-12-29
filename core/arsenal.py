"""Observed production state and the currently authorized mixed-army policy."""

from typing import Any

from game import Point2
from planning.combined import ROUTES, SPECIAL, authorized, goals, guard, recommend
from planning.contingency import recommend as local_mode


def update(p: Any, s: Any, w: Any, b: dict[str, Any], units: Any, counts: Any, cooldown: dict[str, float]) -> None:
    plan = b.get("contingency") or {}
    automation = getattr(p.config, "combined_arms", "")
    active = bool(automation or plan.get("route"))
    rule = recommend(b)
    mode = local_mode(b)
    route, selected = authorized(
        automation, plan.get("source", ""), plan.get("route") or rule, plan.get("mode") or mode, rule, mode
    )
    # An existing ground quota must not starve a newly observed air defense.
    if automation and b["counter"] == "AIR" and plan.get("against") not in (None, "AIR"):
        route = rule
        plan = {}
        selected = mode if automation != "steady" else "L"
    infantry = b["marines"] + b["marauders"]
    tanks = units["terran/siege_tank"] + units["unknown/siegetanksieged"] + units["terran/siege_tank_sieged"]
    requested = route
    reason = guard(b, requested, rule, tanks, units["terran/medivac"]) if plan.get("source") == "model" else None
    if reason:
        route = rule
    targets = goals(route, infantry, b["bases"], b["counter"])
    a = dict(
        route=route,
        requested=requested,
        guard=reason,
        compared=rule
        if automation in {"campaign", "tech"} and plan.get("source") == "model" and route != rule
        else None,
        role=automation,
        local_mode=mode,
        selected=selected,
        plan_id=plan.get("id"),
        counter=b["counter"],
        rule=rule,
        label=ROUTES[route],
        active=active,
        intel=bool(b["species"]),
        danger=not b["available"],
        fixed=automation == "steady",
        tank=tanks,
        med=units["terran/medivac"],
        factory=counts["terran/factory"],
        starport=counts["terran/starport"],
        orbital=counts["terran/orbital_command"],
        targets=targets,
        weapons=sum(f"terran/infantry_weapons_{i}" in w.upgrades for i in range(1, 4)),
        armor=sum(f"terran/infantry_armor_{i}" in w.upgrades for i in range(1, 4)),
        shield="terran/combat_shield" in w.upgrades,
        stim="terran/stimpack" in w.upgrades,
        detection=bool(SPECIAL.intersection(b["species"])),
    )
    # Short saving windows start when the prerequisite and gas are actually available.
    signature = (a["factory"], a["starport"], a["tank"] > 0, a["med"] > 0)
    old = s.variables.get("_arsenal", {})
    saving = (
        active
        and not a["danger"]
        and infantry >= 10
        and b["gas"] >= 100
        and (not a["factory"] or not a["med"] or (targets["tank"] and not a["tank"]))
    )
    since = old.get("saving_since") if saving and signature == old.get("signature") else None
    if saving and (since is None or w.game_time - since >= 38):
        since = w.game_time
    a["reserve"] = since is not None and 0 <= w.game_time - since < 17
    want_base = (
        active
        and (b.get("plan") or {}).get("economy") == "EXPAND"
        and not b["second"]
        and not a["danger"]
        and not b["pressure"]
        and infantry >= 21
        and (a["tank"] + a["med"] >= 2)
    )
    base_start = old.get("base_start") if want_base else None
    if want_base and (base_start is None or w.game_time - base_start >= 120):
        base_start = w.game_time
    a["save_base"] = base_start is not None and 0 <= w.game_time - base_start < 52
    # Prevent endless replacements from postponing infantry upgrades on a mature line.
    mature = bool(
        active
        and not a["danger"]
        and infantry >= 18
        and a["med"]
        and (a["tank"] or not targets["tank"])
        and not a["save_base"]
    )
    research = old.get("research_start") if mature else None
    if mature and (research is None or w.game_time - research >= 55):
        research = w.game_time
    a["research_window"] = research is not None and 0 <= w.game_time - research < 14
    b["arsenal"] = a
    if active:
        s.variables["_arsenal"] = {
            **a,
            "saving_since": since,
            "base_start": base_start,
            "research_start": research,
            "signature": signature,
            "free_tanks": [
                r
                for r, u in p.pool.free.items()
                if u.type_ref in {"terran/siege_tank", "terran/siege_tank_sieged", "unknown/siegetanksieged"}
            ],
            "cooldown": dict(cooldown),
            "revision": p.control.revision,
            "now": w.game_time,
        }
    else:
        s.variables.pop("_arsenal", None)


def expansion_site(
    geometry: dict[str, Any] | None, home: Point2 | None, blocked: set[tuple[float, float]] | None = None
) -> list[float] | None:
    if not geometry or not home:
        return None
    minerals = [Point2(m["x"], m["y"]) for m in geometry.get("mineral_fields", ())]
    sites = [Point2(*p) for p in geometry.get("expansion_sites", ())]
    nearby = [
        p
        for p in sites
        if (p.x, p.y) not in (blocked or set())
        and 14 <= home.distance(p) <= 46
        and sum(m.distance(p) <= 12 for m in minerals) >= 5
    ]
    if not nearby:
        return None
    site = min(nearby, key=home.distance)
    return [site.x, site.y]


class ExpansionSites:
    """Do not retry a rejected mineral cluster until it has had time to clear."""

    def __init__(self) -> None:
        self.blocked: dict[tuple[float, float], float] = {}
        self.pending: tuple[float, tuple[str, ...], tuple[float, float]] | None = None
        self.sequence = -1

    def sent(self, i: Any, now: float) -> None:
        self.pending = (now, tuple(i.unit_refs), (i.target.x, i.target.y))

    def choose(self, port: Any, home: Point2 | None, now: float, current: list[float] | None) -> list[float] | None:
        if self.pending:
            t, workers, site = self.pending
            if now - t > 10:
                self.pending = None
            for error in getattr(port, "last_apply_errors", ()) or ():
                seq = error.get("error_seq", -1)
                if seq <= self.sequence:
                    continue
                self.sequence = seq
                if (
                    self.pending
                    and error.get("reason") == "expansion site blocked or unreachable"
                    and error.get("type_ref") == "terran/command_center"
                    and tuple(error.get("unit_refs", ())) == workers
                    and 0 <= error.get("game_time", -100) - t <= 10
                ):
                    self.blocked[site] = now + 90
                    self.pending = None
                    current = None
                    break
        if current:
            return current
        self.blocked = {k: v for k, v in self.blocked.items() if now < v}
        return expansion_site(getattr(port, "map_geometry", None), home, set(self.blocked))


def restrict(board: dict[str, Any], order: dict[str, Any]) -> None:
    order["route"], order["mode"] = authorized(
        board["arsenal"]["role"], order["source"], order["route"], order["mode"], order["local_route"], order["local"]
    )
