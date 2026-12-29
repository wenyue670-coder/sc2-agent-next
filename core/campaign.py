"""Per-game campaign memory and receipts. Executed only under LivePipeline's game lock."""

from collections import Counter
from typing import Any
from uuid import uuid4

from core import arsenal
from core.arsenal import expansion_site as expansion_site
from game import Point2
from planning import combined, contingency, recovery
from planning.arbitration import resolve
from planning.campaign import COUNTERS, LIFETIME, ROUTES, UPGRADES, options, valid
from planning.horizon import MIN_REMAINING

HALLS = {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}


class Campaign:
    def __init__(self, control: Any):
        self.control = control
        self.p = control.p
        self.sightings: dict[str, list[tuple[float, int]]] = {}
        self.danger_until = -1.0
        self.site: list[float] | None = None
        self.sites = arsenal.ExpansionSites()
        self.latest: dict[str, Any] = {}
        self.last_state: Any = None
        self.generation = 0
        self.cooldown: dict[str, float] = {}
        self.expanded = False
        self.income: list[tuple[float, int]] = []
        self.spare_since: float | None = None
        self.last_seen: dict[str, float] = {}

    def strategy(self) -> Any:
        return self.p.executor.strategies.get(self.p.config.strategy_instance_id)

    def update(self) -> None:
        p = self.p
        s = self.strategy()
        w = p._last_enriched
        self.latest = {}
        if not s or w is None:
            return
        if not (
            s.status == "RUNNING"
            and p.config.macro_enabled
            and p.config.race == "terran"
            and s.ir.source.get("strategy_id") == "sustain_push"
            and s.ir.params.get("adaptive", True)
            and 0 in w.players
        ):
            s.variables.pop("_campaign", None)
            s.variables.pop("_arsenal", None)
            s.variables.pop("_rebuild", None)
            s.variables.pop("_contingency", None)
            return
        now = w.game_time
        me = w.players[0]
        own = [b for b in w.buildings if b.owner == 0]
        halls = [b for b in own if b.type_ref in HALLS]
        ready = [b for b in own if b.progress is None or b.progress >= 1]
        counts = Counter(b.type_ref for b in ready)
        bases = sum(b.type_ref in HALLS for b in ready)
        units = Counter(u.type_ref for u in w.units if u.owner == 0)
        if len(halls) == 1 and p.port and not self.expanded:
            self.site = self.sites.choose(p.port, halls[0].placement.center, now, self.site)
        self.expanded |= len(halls) > 1
        enemies = [u for u in w.units if u.owner > 0 and u.hp > 0]
        if self.last_state is not w:
            self.last_state = w
            self.income = [r for r in self.income if 0 <= now - r[0] <= 90]
            if not self.income or now - self.income[-1][0] >= 1:
                self.income.append((now, me.collected_minerals))
            self.last_seen = {k: t for k, t in self.last_seen.items() if 0 <= now - t <= 75}
            # Tactical sightings include ability threats outside the macro counter categories.
            aliases = {"siegetanksieged": "siege_tank_sieged", "vikingfighter": "viking", "liberatorag": "liberator"}
            names = Counter(aliases.get(name, name) for name in (u.type_ref.split("/")[-1] for u in enemies))
            for name in names:
                if name in {
                    "infestor",
                    "ravager",
                    "viper",
                    "lurkermpburrowed",
                    "dark_templar",
                    "widowmineburrowed",
                    "widow_mine",
                    "ghost",
                    "disruptor",
                    "high_templar",
                    "archon",
                    "sentry",
                    "cyclone",
                    "hellion",
                    "hellbat",
                    "viking",
                    "queen",
                } or any(name in types for types in COUNTERS.values()):
                    self.last_seen["lurker_burrowed" if name == "lurkermpburrowed" else name] = now
            for k, types in COUNTERS.items():
                n = sum(names[name] for name in types)
                recent = [row for row in self.sightings.get(k, []) if 0 <= now - row[0] <= 75]
                if n:
                    if recent and int(now) == int(recent[-1][0]):
                        recent[-1] = (now, max(n, recent[-1][1]))
                    else:
                        recent.append((now, n))
                self.sightings[k] = recent[-80:]
        reports = {
            k: dict(count=max(n for _, n in rows), age=int(now - rows[-1][0]))
            for k, rows in self.sightings.items()
            if rows
        }
        mode = "UNKNOWN"
        for k, threshold in (("AIR", 1), ("HEAVY", 2), ("LIGHT", 4)):
            if reports.get(k, {}).get("count", 0) >= threshold:
                mode = k
                break
        anchors = [h.placement.center for h in halls if h.placement.center is not None]
        if self.site:
            anchors.append(Point2(*self.site))
        battle = s.variables.get("_battle", {})
        decision = battle.get("decision", {})
        if (
            self.control.forecast.get("inbound")
            or battle.get("goal_kind") == "defend"
            or any(
                (u.combat is None or u.combat.ground_dps > 0) and any(u.pos.distance(a) <= 22 for a in anchors)
                for u in enemies
            )
            or any(
                b.owner > 0
                and b.placement.center is not None
                and any(b.placement.center.distance(a) <= 15 for a in anchors)
                for b in w.buildings
            )
        ):
            self.danger_until = now + 18
        danger = now < self.danger_until
        available = bool(bases and counts["terran/barracks"] >= 1 and not danger)
        # Explicit match settings and own units only. No opponent observations
        # are inferred from map, elapsed time, or random seed.
        opening_risk = (
            p.config.difficulty.lower() in {"harder", "veryhard"}
            and p.config.opponent_race.lower() == "zerg"
            and now < 275
            and bases == 1
            and not self.expanded
        )
        limit = p.config.game_seconds
        order = s.variables.get("_campaign")
        if order and not order["since"] <= now < order["until"]:
            s.variables.pop("_campaign", None)
            order = None
            self.generation += 1
        active = None
        progress = ""
        if order:
            active = {k: order[k] for k in ("id", "route", "economy", "evidence", "since", "until")}
            route = order["route"]
            pierce = mode != "AIR" and (mode == "HEAVY" or route == "PIERCE")
            goal = UPGRADES[route]
            progress = (
                "升级已完成"
                if goal in w.upgrades
                else "采气准备"
                if not counts["terran/refinery"]
                else "等待科技实验室"
                if pierce and not counts["terran/barracks_tech_lab"]
                else "工程站准备"
                if not counts["terran/engineering_bay"]
                else "等待升级或研究中"
            )
            if order["economy"] == "EXPAND":
                progress += "，二矿投产" if bases >= 2 else "，二矿在建" if len(halls) > 1 else "，等待安全扩张窗口"
            if danger:
                progress = "基地警戒，暂停新增投资。" + progress
            order.update(
                prepare=bool(opening_risk and order.get("arbitrated")),
                expansion_expired=bool(order.get("arbitrated") and limit and limit - now < MIN_REMAINING),
                danger=danger,
                site=self.site,
                expanded=self.expanded,
                owns_gas="campaign_gas" in self.cooldown,
                counter=mode,
                pierce=pierce,
                cooldown=dict(self.cooldown),
                bases=bases,
                upgrade=goal,
            )
        middle = next((r for r in self.income if now - r[0] <= 45), self.income[-1])
        mined = me.collected_minerals - middle[1]
        dt = now - middle[0]
        before = middle[0] - self.income[0][0]
        prior = 60 * (middle[1] - self.income[0][1]) / before if before >= 25 else None
        rate = int(60 * mined / dt) if dt >= 25 and mined > 0 else None
        spare = bool(
            self.site
            and len(halls) == 1
            and not self.expanded
            and units["terran/scv"] >= 18
            and counts["terran/barracks"] >= 2
            and units["terran/marine"] + units["terran/marauder"] >= (20 if opening_risk else 6)
            and me.minerals >= (650 if opening_risk else 550)
            and me.supply_cap - me.supply_used > 2
            and not danger
        )
        if not spare:
            self.spare_since = None
        elif self.spare_since is None or self.spare_since > now:
            self.spare_since = now
        prepared = s.variables.get("_contingency")
        if prepared and (
            prepared["revision"] != self.control.revision or not prepared["since"] <= now < prepared["until"]
        ):
            s.variables.pop("_contingency", None)
            prepared = None
        self.latest = dict(
            now=now,
            contingency=dict(prepared) if prepared else None,
            exchange=decision.get("exchange"),
            last_fight=battle.get("last_fight"),
            opening_risk=opening_risk,
            rate=rate,
            researching=any(b.type_ref == "terran/engineering_bay" and b.production.get("queue") for b in ready),
            species=sorted(self.last_seen),
            spare=spare,
            surplus_seconds=int(now - self.spare_since) if spare and self.spare_since is not None else 0,
            remaining=max(0, int(limit - now)) if limit else None,
            declining=bool(rate is not None and prior and rate < prior * 0.8),
            identity=s.strategy_start_time,
            generation=self.generation,
            available=available,
            plan=active,
            progress=progress,
            counter=mode,
            sightings=reports,
            second=len(halls) > 1,
            expandable=bool(
                self.site and ((len(halls) == 1 and not self.expanded and units["terran/scv"] >= 18) or len(halls) == 2)
            ),
            minerals=me.minerals,
            gas=me.vespene,
            used=me.supply_used,
            cap=me.supply_cap,
            bases=bases,
            bars=counts["terran/barracks"],
            bay=counts["terran/engineering_bay"],
            labs=counts["terran/barracks_tech_lab"],
            workers=units["terran/scv"],
            marines=units["terran/marine"],
            marauders=units["terran/marauder"],
            losses=battle.get("failed_waves", 0),
            formation=decision.get("in_formation", 0),
            pressure=bool(
                s.active_step_id == "attack"
                and decision.get("local_enemy_power", 0) > decision.get("own_power", 0) * 1.2
            ),
            attack=int(UPGRADES["WEAPONS"] in w.upgrades),
            armor=int(UPGRADES["PLATING"] in w.upgrades),
        )

        arsenal.update(p, s, w, self.latest, units, counts, self.cooldown)
        response = s.variables.get("_rebuild")
        event = battle.get("setback") or {}
        if response and (
            not available
            or response["episode"] != event.get("id")
            or response["revision"] != self.control.revision
            or not response["since"] <= now < response["until"]
            or s.active_step_id not in {"retreat", "regroup"}
            or (response["mode"] == "P" and mode == "AIR")
        ):
            s.variables.pop("_rebuild", None)
            response = None
        self.latest["recovery"] = recovery.board(self.latest, battle, s.active_step_id, response)

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.update()
        s = self.strategy()
        prev = s.variables.get("_campaign") if s else None
        response = s.variables.get("_rebuild") if s else None
        if payload.get("cancel") and s and payload["cancel"] == s.variables.get("_contingency", {}).get("id"):
            s.variables.pop("_contingency", None)
            msg = "已停止战术预案。"
        elif "policy" in payload:
            state = dict(
                campaign=self.latest, session_id=self.control.session_id, control_revision=self.control.revision
            )
            if not s or not contingency.valid(state, payload):
                return dict(ok=False, error="预案已失效。")
            now = self.latest["now"]
            mode = payload["policy"]
            order = dict(
                id=uuid4().hex[:12],
                mode=mode,
                local=contingency.recommend(self.latest),
                since=now,
                until=now + contingency.DURATION,
                revision=payload["revision"],
            )
            if payload.get("route"):
                order.update(
                    route=payload["route"],
                    local_route=self.latest["arsenal"]["rule"],
                    against=self.latest["counter"],
                    until=now + combined.DURATION,
                    source=payload["source"],
                )
                arsenal.restrict(self.latest, order)
            s.variables["_contingency"] = order
            self.generation += 1
            self.update()
            return dict(ok=True, status="prepared", reply=contingency.MODES[order["mode"]], contingency=dict(order))
        elif payload.get("cancel") and s and response and response["id"] == payload["cancel"]:
            s.variables.pop("_rebuild", None)
            msg = "已停止本波恢复方案。"
        elif "episode" in payload:
            state = dict(
                campaign=self.latest, session_id=self.control.session_id, control_revision=self.control.revision
            )
            if not s or not recovery.valid(state, payload):
                return dict(ok=False, status="stale", error="本波已结束或战况变化。")
            now = self.latest["now"]
            choice = payload["mode"]
            s.variables["_rebuild"] = dict(
                id=uuid4().hex[:12],
                episode=payload["episode"],
                local=self.latest["recovery"]["rule"],
                mode=choice,
                since=now,
                until=min(now + 75, self.latest["recovery"]["start"] + 105),
                revision=payload["revision"],
            )
            self.generation += 1
            self.update()
            return dict(
                ok=True, status="rebuilding", reply=recovery.LABELS[choice], response=self.latest["recovery"]["active"]
            )
        elif payload.get("cancel") and prev and payload["cancel"] == prev["id"]:
            del s.variables["_campaign"]
            msg = "已停止新增投资，已提交的订单保留。"
        elif (
            s
            and "answer" in payload
            and isinstance(payload["answer"], str)
            and len(payload["answer"].split()) == 3
            and valid(
                dict(campaign=self.latest, session_id=self.control.session_id, control_revision=self.control.revision),
                payload,
            )
        ):
            route, eco, evidence = payload["answer"].upper().split()
            if payload.get("arbitrated") and resolve(self.latest, (route, eco, evidence), "model")[0][:2] != (
                route,
                eco,
            ):
                return dict(ok=False, status="stale", error="执行前的投资条件发生变化，请重新判断。")
            now = self.latest["now"]
            s.variables["_campaign"] = dict(
                arbitrated=bool(payload.get("arbitrated")),
                id=uuid4().hex[:12],
                route=route,
                economy=eco,
                evidence=evidence,
                since=now,
                until=now + LIFETIME,
            )
            msg = ROUTES[route] + "。" + options(self.latest)[1][eco] + "。"
        else:
            return dict(ok=False, status="rejected", error="对局、威胁或投资方案已变化，请重新评估。")
        self.generation += 1
        self.update()
        return dict(
            ok=True, status="armed" if self.latest.get("plan") else "cancelled", reply=msg, plan=self.latest.get("plan")
        )

    def submitted(self, intents: list[Any], now: float) -> None:
        delays = {
            "campaign_expand": 35,
            "campaign_bay": 15,
            "campaign_shift": 15,
            "campaign_upgrade": 12,
            "campaign_gas": 12,
            "campaign_release": 5,
        }
        for i in intents:
            if (i.reason or "").startswith("arms_"):
                self.cooldown[i.reason] = now + (12 if i.kind == "build" else 4)
            if i.reason == "arms_factory_tech_lab":
                self.cooldown.setdefault("arms_alternate_host", now + 45)
            if i.reason == "campaign_expand":
                self.sites.sent(i, now)
            if i.reason in delays:
                self.cooldown[i.reason] = now + delays[i.reason]
