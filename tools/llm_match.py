"""Exercise the real SC2 port and the cockpit HTTP contract with a live completion provider.

This is a stepped or realtime local computer match. The original scenarios confirm only exact
Marine orders. The command scenario accepts one listed posture at a time. No debug game features.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from math import hypot
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from agent.llm import OpenAICompatibleLLMClient
from api import LiveProviders, create_app
from core.live_pipeline import LivePipeline, LivePipelineConfig
from driver import RealSc2GamePort
from planning.battlefield import brief
from tools.campaign_trial import CampaignTrial
from tools.contact_trial import ContactTrace
from tools.dynamic_trial import DynamicTrial
from tools.match_economy import economy

MARINE = "terran/marine"
GOALS = {
    "reinforce": "结合当前产能，尽快训练两名枪兵支援前线。只规划这批增援，保持当前战术。",
    "adjust": "结合当前战况，分两批训练枪兵，每批两名。只安排这两批，保持当前战术。",
}
CHANGE = "第一批继续生产，把后续增援缩减为一名枪兵。只修改第二批，保持原战术。"


def marine_plan(draft: dict[str, Any], counts: list[int], *, resize: bool = False) -> bool:
    mission = draft.get("mission") or {}
    steps = mission.get("steps") or []
    # Waiting for a batch's supply is read-only and doesn't broaden confirmation.
    steps = [s for s in steps if not (s.get("action") == "wait_supply" and s.get("count") in {1, 2})]
    return bool(
        draft.get("ok")
        and (
            mission.get("source") == "model"
            or (
                resize
                and counts == [2, 1]
                and mission.get("source") == "local"
                and (mission.get("change") or {}).get("retained")
            )
        )
        and len(steps) == len(counts)
        and all(
            s.get("action") == "train" and s.get("type_ref") == MARINE and s.get("count") == n
            for s, n in zip(steps, counts, strict=True)
        )
    )


def final_observation(raw: Any) -> bool:
    # A lone production structure can fall before a request for the next game loop returns.
    own = [b for b in raw.buildings if b.owner == 0]
    production = {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress", "terran/barracks"}
    return (len(own) <= 1 or not any(b.type_ref in production for b in own)) and not any(
        u.owner == 0 and u.type_ref in {MARINE, "terran/marauder"} for u in raw.units
    )


class Match:
    def __init__(
        self,
        out: Path,
        case: str,
        client: Any,
        seconds: int,
        difficulty: str,
        realtime: bool = False,
        field_review: bool = False,
        seed: int | None = None,
        dynamic: bool = False,
        map_name: str = "AcropolisLE",
        tactics: bool = False,
        combined_arms: str = "",
        opponent: str = "zerg",
    ):
        self.last_window: tuple[Any, ...] | None = None
        self.choose_after = 0.0
        self.active: dict[str, Any] | None = None
        self.effects: set[str] = set()
        self.next_echo = 0.0
        self.seed = seed
        self.realtime = realtime
        self.field_review = field_review
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="match") if realtime else None
        self.pending: Future[None] | None = None
        self.log_lock = Lock()
        self.closed = False
        self.next_check = 0.0
        self.max_gap = 0.0
        self.out = out
        self.case = case
        self.combined_arms = combined_arms
        from tools.arms_trace import ArmsTrace

        self.arms = ArmsTrace() if combined_arms else None
        self.client = client
        self.now = 0.0
        self.steps = 0
        self.poll_current = False
        self.calls = 0
        self.dynamic = dynamic
        self.contact = ContactTrace() if tactics else None
        self.trial = DynamicTrial(tactics) if dynamic else CampaignTrial()
        self.seen_infantry: set[str] = set()
        self.elapsed = time.perf_counter()
        self.events = 0
        self.errors = 0
        self.blocked = 0.0
        self.prev_blocked = False
        self.advice_id = ""
        self.adjustment = ""
        self.warning = False
        self.submitted: Counter[str] = Counter()
        self.done: set[str] = set()
        self.last_sample = -60.0
        self.next_trace = 0.0
        self.next_economy = 0.0
        self.latest_infantry: dict[str, dict[str, Any]] = {}
        self.leased_infantry: set[str] = set()
        self.orders: Counter[str] = Counter()
        self.faults = 0
        self.production: tuple[Any, ...] = ()
        self.origin = ""
        self.pipeline = LivePipeline(
            LivePipelineConfig(
                map_name=map_name,
                game_seconds=seconds,
                strategy_ref="sustain_push",
                group_type_ref=MARINE,
                macro_enabled=True,
                combined_arms=combined_arms,
                opponent_race=opponent,
                difficulty=difficulty,
            )
        )
        self.port = RealSc2GamePort(
            map_name=map_name,
            sink=self.sink,
            race="terran",
            opponent_race=opponent,
            difficulty=difficulty,
            realtime=realtime,
            step_delay=0,
            game_time_limit=seconds,
            random_seed=seed,
        )
        self.pipeline.port = self.port
        self.pipeline.on_intents_submitted = self.intents
        app = create_app(
            LiveProviders(
                live_state_provider=self.pipeline.state_provider,
                flow_editor=self.pipeline,
                runtime_command_handler=self.pipeline.runtime_handler,
            ),
            llm_client=self,
        )
        self.http = TestClient(app, base_url="http://127.0.0.1:8000")
        self.http.headers["X-SC2-Session"] = self.pipeline.control.session_id

    def log(self, kind: str, **values: Any) -> None:
        row = {"at": round(self.now, 2), "kind": kind, **values}
        with self.log_lock, (self.out / "match.jsonl").open("a", encoding="utf8") as fp:
            print(json.dumps(row, ensure_ascii=False), file=fp)
        if kind in {"start", "end", "request", "error", "http", "sample"}:
            print("MATCH", json.dumps(row, ensure_ascii=False)[:420], flush=True)

    def complete(self, prompt: str) -> str:
        self.calls += 1
        if (
            self.calls > (7 if self.case == "command" else 6 if self.combined_arms else 5)
            or self.pipeline.control.session_id in prompt
        ):
            raise ValueError("Unexpected completion request")
        started = time.perf_counter()
        frame = self.steps
        game = self.now
        self.log("request", n=self.calls, characters=len(prompt))
        classify = getattr(self.client, "complete_campaign", None) if self.case == "campaign" else None
        answer = (classify or self.client.complete)(prompt)
        self.log(
            "response",
            n=self.calls,
            elapsed=round(time.perf_counter() - started, 3),
            frames_advanced=self.steps - frame,
            game_advanced=round(self.now - game, 2),
            content=answer[:2500],
        )
        return answer

    def intents(self, batch: list[Any]) -> None:
        for i in batch:
            if self.arms:
                self.arms.submitted(self, i)
            if self.contact:
                self.contact.record(self, i)
                strategy = self.pipeline.executor.strategies.get(self.pipeline.config.strategy_instance_id)
                d = strategy.variables.get("_battle", {}).get("decision", {}) if strategy else {}
                if d.get("maneuver") and i.reason == "flow" and i.kind == "attack" and hasattr(i.target, "x"):
                    self.log(
                        "leg_order",
                        mode=d["maneuver"],
                        target=list(i.target),
                        count=len(i.unit_refs),
                        leased=sum(r in self.pipeline.pool.user_leased for r in i.unit_refs),
                    )
            self.submitted[i.kind + " " + str(i.type_ref or "")] += 1
            if i.kind in {"train", "build", "research"} or str(i.reason).startswith("campaign"):
                self.log(
                    "investment",
                    action=i.kind,
                    unit=i.type_ref,
                    reason=i.reason,
                    point=list(i.target) if hasattr(i.target, "x") else None,
                )
            if i.type_ref in {MARINE, "terran/marauder"} and i.kind in {
                "attack",
                "focus_fire",
                "move",
                "hold_position",
                "stop",
            }:
                point = list(i.target) if hasattr(i.target, "x") else None
                for ref in i.unit_refs:
                    self.latest_infantry[ref] = {
                        "at": self.now,
                        "kind": i.kind,
                        "why": i.reason,
                        "point": point,
                        "tag": str(i.target) if isinstance(i.target, str) else None,
                    }
            if str(i.reason).startswith(("field_", "reinforce_")):
                self.orders[str(i.reason)] += len(i.unit_refs)

    def post(self, path: str, **body: Any) -> dict[str, Any]:
        if self.closed:
            return {"ok": False, "error": "match ended"}
        started = time.perf_counter()
        response = self.http.post("/api/" + path, json=body)
        data = response.json()
        mission = data.get("mission") or {}
        self.log(
            "http",
            path=path,
            latency_ms=round(1000 * (time.perf_counter() - started), 1),
            ok=data.get("ok", response.is_success),
            status=data.get("status"),
            error=data.get("error"),
            reply=data.get("reply"),
            source=mission.get("source"),
            steps=[s["label"] for s in mission.get("steps", [])],
        )
        if data.get("advice_id"):
            self.advice_id = data["advice_id"]
        return data

    def try_plan(self, replace: bool = False) -> None:
        if replace:
            draft = self.post("plan/replan", plan_id=self.origin, message=CHANGE, quick=self.realtime)
            expected = [2, 1]
        else:
            draft = self.post("plan/advise", mode="mission", message=GOALS[self.case])
            expected = [2, 2] if self.case == "adjust" else [2]
        if not marine_plan(draft, expected, resize=replace and self.realtime):
            self.log("skip", reason="outside preset confirmation scope or no valid preview", expected=expected)
            return
        ref = {key: draft[key] for key in ("session_id", "plan_id", "revision")}
        if self.post("plan/apply", **ref).get("ok"):
            self.origin = ref["plan_id"]
            self.applied_at = self.now

    def command(self, state: dict[str, Any]) -> None:
        board = state.get("command_board") or {}
        if self.calls >= 7 or not 125 <= self.now < self.pipeline.config.game_seconds - 38 or not board.get("choices"):
            return
        # One fresh comparison per window. Do not queue stale prompts during a call.
        phase = "regroup" if board["phase"] == "retreat" else board["phase"]
        key = (phase, board["wave"])
        if key == self.last_window and self.now < self.choose_after:
            return
        self.last_window = key
        self.choose_after = self.now + (100 if phase == "regroup" else 55)
        self.log("window", board=board)
        result = self.post("posture/preview")
        if not result.get("ok"):
            self.choose_after = self.now + 8
            return
        self.log("choice", n=self.calls, choice=result["choice"], evidence=result["evidence"], status=result["status"])
        if result.get("status") == "preview" and result["choice"] in board["choices"]:
            applied = self.post("posture/apply", ticket=result["ticket"])
            if applied.get("ok"):
                self.log("armed", n=self.calls, order=applied["order"])

    def witness(self, state: dict[str, Any], raw: Any) -> None:
        board = state.get("command_board") or {}
        order = board.get("active")
        if order and order.get("effect") and order["id"] not in self.effects:
            self.effects.add(order["id"])
            self.log("effect", order=order)
        if self.active and (not order or self.active["id"] != order["id"]):
            self.log("released", ref=self.active["id"], phase=board.get("phase"), front=board.get("front"))
        self.active = order
        if board.get("phase") != "attack":
            return
        # Check native attack-move orders from a later observation. Exclude player leases.
        signals: Counter[str] = Counter()
        for u in raw.units:
            sent = self.latest_infantry.get(u.unit_ref)
            if not sent or sent["kind"] != "attack" or not sent["point"] or not 0 < self.now - sent["at"] <= 4:
                continue
            if u.unit_ref in self.pipeline.pool.user_leased or not u.orders:
                continue
            cmd = u.orders[0]
            pos = cmd.get("target_point")
            if (
                pos
                and "ATTACK" in str(cmd.get("ability", "")).upper()
                and hypot(pos["x"] - sent["point"][0], pos["y"] - sent["point"][1]) <= 2.5
            ):
                signals[sent["why"]] += 1
        if signals and self.now >= self.next_echo:
            self.log("observed", orders=dict(signals), front=board.get("front"), phase=board["phase"])
            self.next_echo = self.now + 1

    def handle(self, state: dict[str, Any]) -> None:
        if self.case in {"local", "campaign"}:
            self.trial.tick(self, state)
            return
        if self.case == "command":
            self.command(state)
            return
        if self.advice_id and not self.closed:
            result = self.http.get("/api/advice/" + self.advice_id).json()
            if result.get("status") != "pending":
                self.log("advice", status=result.get("status"), reply=result.get("reply"))
                self.advice_id = ""

        def due(name: str, t: float) -> bool:
            if name in self.done or self.now < t:
                return False
            self.done.add(name)
            return True

        if due("preference", 10):
            self.post("command", message="记住，这局优先保持现有持续进攻战术，用小批枪兵增援。")
        if due("mission", 100 if self.case == "reinforce" else 155):
            self.log("context", situation=brief(state))
            self.try_plan()
        if self.case == "adjust" and self.origin and due("adjust", getattr(self, "applied_at", 155) + 2):
            self.log("context", situation=brief(state))
            self.try_plan(True)
        if due("advice", 245):
            self.log("context", situation=brief(state))
            self.post(
                "command", quick=self.realtime, message="结合我刚才的偏好，现在应该怎么办？当前进攻的主要瓶颈是什么？"
            )
        if due("debrief", 365):
            self.post("command", quick=self.realtime, message="请复盘刚才的进攻，哪些变化值得关注？")

        if self.field_review and self.realtime and due("field_review", 465):
            self.log("context", situation=brief(state))
            self.post("command", quick=True, message="结合主攻目标、侦察进展和滞留兵力，现在应该如何收尾？")

    def dispatch(self, state: dict[str, Any]) -> None:
        if self.worker is None:
            self.handle(state)
            return
        if self.pending:
            if not self.pending.done():
                return
            job, self.pending = self.pending, None
            job.result()
        # Never enqueue snapshots behind a model call. Read the next fresh frame.
        if self.now >= self.next_check:
            self.next_check = self.now + 0.5
            self.pending = self.worker.submit(self.handle, state)

    def trace(self, raw: Any) -> None:
        # Record changes of ownership without altering the player takeover policy.
        leased = set(self.pipeline.pool.user_leased)
        newly_leased = leased - self.leased_infantry
        self.leased_infantry = leased
        if newly_leased:
            for u in raw.units:
                if u.unit_ref not in newly_leased or u.type_ref not in {MARINE, "terran/marauder"}:
                    continue
                sent = self.latest_infantry.get(u.unit_ref)
                self.log(
                    "handoff",
                    at_unit=list(u.pos),
                    source=sent,
                    observed=[
                        {k: order.get(k) for k in ("ability", "target_point", "target_tag")} for order in u.orders[:4]
                    ],
                )
        if self.now < self.next_trace:
            return
        self.next_trace = self.now + 5
        p = self.pipeline
        strategy = p.executor.strategies.get(p.config.strategy_instance_id)
        if not strategy:
            return
        memory = strategy.variables.get("_battle", {})
        d = memory.get("decision", {})
        target = d.get("target")
        if not target:
            return
        units = [u for u in raw.units if u.owner == 0 and u.type_ref in {MARINE, "terran/marauder"}]
        members = set(p.pool.flow_leased.get(p.config.group_id, ()))
        squad = [u for u in units if u.unit_ref in members]
        idle = [u for u in units if not u.orders and u.unit_ref not in p.pool.user_leased]

        def distance(u: Any) -> float:
            return hypot(target[0] - u.pos.x, target[1] - u.pos.y)

        enemies = [u for u in raw.units if u.owner > 0]
        ops = strategy.variables.get("_field", {})
        scouts = [u for u in units if u.unit_ref in ops.get("scouts", {})]
        sites = []
        for b in raw.buildings:
            pos = b.placement.center
            if b.owner <= 0 or pos is None:
                continue
            sites.append(
                dict(
                    kind=b.type_ref,
                    point=[round(x, 1) for x in pos],
                    hp=round(b.hp),
                    goal=round(hypot(target[0] - pos.x, target[1] - pos.y), 1),
                    closest=round(min((u.pos.distance(pos) for u in squad), default=999), 1),
                    scout=any(u.pos.distance(pos) <= 10 for u in scouts),
                )
            )
        self.log(
            "field",
            sites=sites,
            defense_line=d.get("defense_line"),
            maneuver=d.get("maneuver"),
            destination=d.get("destination"),
            own_power=d.get("own_power"),
            required=d.get("required_wave"),
            damage_age=round(self.now - memory["_pursuit_damage_at"], 2) if "_pursuit_damage_at" in memory else None,
            focus_echo=sum(
                any(
                    str(order.get("target_tag")) == ops.get("finishing", {}).get(u.unit_ref, {}).get("target")
                    and "ATTACK" in str(order.get("ability", "")).upper()
                    for order in u.orders
                )
                for u in squad
            ),
            endgame=d.get("endgame"),
            scout_count=len(scouts),
            scout_pts=[[round(x, 1) for x in u.pos] for u in scouts],
            player_leased=sum(u.unit_ref in p.pool.user_leased for u in units),
            phase=strategy.active_step_id,
            rallied=d.get("rallied"),
            recovery=memory.get("setback"),
            rebuild=d.get("rebuild_mode"),
            intercept=d.get("intercept", False),
            original_required=d.get("original_required"),
            staged=len(strategy.variables.get("_assembly", {}).get("near", [])),
            early_regroups=memory.get("early_regroups", 0),
            quick_searches=memory.get("quick_searches", 0),
            split_searches=ops.get("split_searches", 0),
            in_formation=d.get("in_formation"),
            goal_kind=memory.get("goal_kind"),
            followers_sent=strategy.variables.get("_followers_sent", 0),
            columns=int(bool(strategy.variables.get("_reinforcement_batch")))
            + int(bool(strategy.variables.get("_following"))),
            guard_orders=strategy.variables.get("_guard_orders", 0),
            arrivals=strategy.variables.get("_arrivals", 0),
            reason=d.get("reason"),
            mode=d.get("objective_status"),
            goal=[round(x, 1) for x in target],
            army=len(units),
            front=len(squad),
            front_distance=round(sum(map(distance, squad)) / len(squad), 1) if squad else None,
            at_goal=sum(distance(u) <= 12 for u in squad),
            idle=len(idle),
            idle_far=sum(distance(u) > 20 for u in idle),
            free=len([u for u in units if u.unit_ref in p.pool.free]),
            enemy=dict(Counter(u.type_ref for u in enemies)),
            structures=dict(Counter(b.type_ref for b in raw.buildings if b.owner > 0)),
            contact_power=d.get("local_enemy_power"),
            coverage=d.get("coverage_unseen"),
            near_goal=dict(Counter(u.type_ref for u in enemies if distance(u) <= 12)),
            orders=dict(self.orders),
            field=d.get("field"),
            visible_sites=d.get("visible_sites"),
            known_sites=d.get("known_sites"),
        )
        self.orders.clear()

    def run_match(self) -> None:
        """Scope the last-building observation fallback to this standalone benchmark."""
        if not self.realtime:
            self.port.start()
            return
        import sc2.main as sdk

        original = sdk.Client
        match = self

        class MatchClient(original):
            async def observation(self, game_loop: int | None = None) -> Any:
                if game_loop is not None and match.poll_current:
                    # A future target can fall beyond the final game loop. Keep
                    # pacing locally and ask SC2 for current observations instead.
                    while True:
                        await asyncio.sleep(min(4, max(1, game_loop - int(match.now * 22.4))) / 22.4)
                        result = await asyncio.wait_for(super().observation(), timeout=60)
                        if self._game_result or result.observation.observation.game_loop >= game_loop:
                            return result
                return await asyncio.wait_for(super().observation(game_loop), timeout=60)

        sdk.Client = MatchClient
        try:
            self.port.start()
        finally:
            sdk.Client = original

    def monitor(self, task: asyncio.Task[Any], finished: Event) -> None:
        """Only record stalled stages, without frame locals or polling the SC2 connection."""
        previous = self.steps
        while not finished.wait(40):
            if self.steps == previous:
                chain = []
                current: Any = task.get_coro()
                for _ in range(24):
                    if current is None:
                        break
                    chain.append(getattr(current, "__qualname__", type(current).__name__))
                    current = getattr(current, "cr_await", None)
                self.log("stalled", frames=previous, waiting=chain)
            previous = self.steps

    def sink(self, raw: Any) -> None:
        try:
            if self.steps == 0 and self.realtime and hasattr(self, "finished"):
                task = asyncio.current_task()
                if task:
                    Thread(target=self.monitor, args=(task, self.finished), daemon=True).start()
            if self.prev_blocked:
                self.blocked += max(0, raw.game_time - self.now)
            self.max_gap = max(self.max_gap, raw.game_time - self.now)
            self.now = raw.game_time
            self.steps += 1
            if self.realtime and self.now >= 120:
                current = final_observation(raw)
                if self.poll_current != current:
                    self.poll_current = current
                    self.log("observation_mode", current=current)
            me = raw.players[0]
            blocked = 0 < me.supply_cap <= me.supply_used
            if self.prev_blocked != blocked:
                self.log("supply", blocked=blocked, used=me.supply_used, cap=me.supply_cap)
            self.prev_blocked = blocked
            if self.arms:
                self.arms.observe(self, raw)
            state = self.pipeline.on_raw_state(raw)
            current = self.pipeline.executor.strategies.get(self.pipeline.config.strategy_instance_id)
            decision = current.variables.get("_battle", {}).get("decision", {}) if current else {}
            if self.contact:
                self.contact.observe(self, raw, current, decision)
            if decision.get("time") == self.now:
                setback = current.variables.get("_battle", {}).get("setback") if current else None
                signature = (
                    (
                        setback.get("id"),
                        decision.get("rebuild_mode"),
                        decision.get("required_wave"),
                        decision.get("rule_required"),
                    )
                    if setback
                    else None
                )
                if signature != getattr(self, "last_recovery", None):
                    self.last_recovery = signature
                    self.log(
                        "rebuilding",
                        episode=setback,
                        mode=decision.get("rebuild_mode"),
                        required=decision.get("required_wave"),
                        original=decision.get("original_required"),
                        rule_required=decision.get("rule_required"),
                        workers=sum(u.owner == 0 and u.type_ref == "terran/scv" for u in raw.units),
                        army=sum(u.owner == 0 and u.type_ref in {MARINE, "terran/marauder"} for u in raw.units),
                        reason=decision.get("reason"),
                        phase=current.active_step_id if current else None,
                    )
            if decision.get("time") == self.now and decision.get("redirected"):
                self.log(
                    "redirect",
                    mode=decision.get("objective_status"),
                    current=decision.get("site_current"),
                    worker_bypass=decision.get("worker_bypass", False),
                    stall=decision.get("no_progress_s"),
                )
            current = {u.unit_ref for u in raw.units if u.owner == 0 and u.type_ref in {MARINE, "terran/marauder"}}
            self.seen_infantry.update(current)
            if self.now >= self.next_economy:
                self.next_economy = self.now + 5
                self.log(
                    "economy",
                    **economy(raw),
                    campaign=state.get("campaign"),
                    produced=len(self.seen_infantry),
                    missing=len(self.seen_infantry - current),
                )
            self.trace(raw)
            if self.case in {"local", "command", "campaign"}:
                self.witness(state, raw)
            outlook = state.get("forecast") or {}
            change = outlook.get("adjustment", "")
            warning = outlook.get("supply_eta") is not None or bool(
                outlook.get("inbound") or outlook.get("check_progress")
            )
            if (change and change != self.adjustment) or (warning and not self.warning):
                self.log("forecast", used=me.supply_used, cap=me.supply_cap, minerals=me.minerals, **outlook)
            self.adjustment = change
            self.warning = warning
            for event in state["review_events"]:
                if event["id"] > self.events:
                    self.events = event["id"]
                    self.log("event", event=event)
            for error in self.port.last_apply_errors:
                if error["error_seq"] > self.errors:
                    self.errors = error["error_seq"]
                    self.log(
                        "rejection", reason=error.get("reason"), order=error.get("kind"), target=error.get("type_ref")
                    )
            if self.now - self.last_sample >= 60:
                self.last_sample = self.now
                strategy = self.pipeline.executor.strategies.get(self.pipeline.config.strategy_instance_id)
                decision = strategy.variables.get("_battle", {}).get("decision", {}) if strategy else {}
                self.log(
                    "sample",
                    minerals=me.minerals,
                    used=me.supply_used,
                    cap=me.supply_cap,
                    army=state["battlefield"].get("army"),
                    buildings=dict(Counter(b.type_ref for b in raw.buildings if b.owner == 0)),
                    tactics=state["battlefield"]["tactics"],
                    objective=decision.get("objective_status"),
                    reason=decision.get("reason"),
                    check_progress=bool(outlook.get("check_progress")),
                    enemy_structures=state["battlefield"].get("enemy_structures", {}),
                    errors=self.errors,
                )
            if 90 <= self.now <= 225:
                queues = sorted(
                    ",".join(b.production.get("queue", ()))
                    for b in raw.buildings
                    if b.owner == 0 and b.type_ref == "terran/barracks" and b.progress >= 1
                )
                marines = sum(u.type_ref == MARINE and u.owner == 0 for u in raw.units)
                active = state.get("mission") or {}
                signature = (marines, tuple(queues), active.get("status"), active.get("index"))
                if signature != self.production:
                    self.production = signature
                    self.log(
                        "production",
                        marines=marines,
                        barracks=queues,
                        status=active.get("status"),
                        index=active.get("index"),
                    )
            self.dispatch(state)
        except Exception as exc:
            self.faults += 1
            if self.faults <= 3:
                self.log("error", error=type(exc).__name__, reason=str(exc)[:200])

    def play(self) -> int:
        config = self.pipeline.config
        self.log(
            "start",
            case=self.case,
            dynamic=self.dynamic,
            tactics=bool(self.contact),
            combined_arms=self.combined_arms,
            realtime=self.realtime,
            field_review=self.field_review,
            model=self.client.model if self.client is not None else None,
            seed=self.seed,
            map=config.map_name,
            difficulty=config.difficulty,
            seconds=config.game_seconds,
            strategy=config.strategy_ref,
            race=config.race,
            opponent=config.opponent_race,
            history=self.pipeline.control.openings,
        )
        self.finished = Event()
        try:
            self.run_match()
        finally:
            self.finished.set()
            self.closed = True
            if isinstance(self.client, FileExchange):
                self.client.closed = True
            if self.worker:
                self.worker.shutdown(wait=True)
                if self.pending and self.pending.exception():
                    self.faults += 1
            self.http.close()
            self.log(
                "end",
                result=self.port.last_result,
                max_game_gap=round(self.max_gap, 3),
                frames=self.steps,
                calls=self.calls,
                errors=self.errors,
                blocked=round(self.blocked, 2),
                faults=self.faults,
                wall=round(time.perf_counter() - self.elapsed, 1),
                intents=dict(self.submitted),
            )
        return int(bool(self.faults or not self.port.last_result or (not self.calls and self.case != "local")))


class FileExchange:
    """A local relay for environments where only the host has access to the model."""

    def __init__(self, path: Path, model: str):
        self.path = path
        self.model = model
        self.counter = 0
        self.closed = False

    def complete(self, prompt: str) -> str:
        self.counter += 1
        n = self.counter
        dst = self.path / f"request-{n}.txt"
        pending = dst.with_suffix(".pending")
        pending.write_text(prompt, encoding="utf8")
        pending.replace(dst)
        print("NEED", n, flush=True)
        end = time.perf_counter() + 120
        answer = self.path / f"answer-{n}.txt"
        while not self.closed and time.perf_counter() < end:
            if answer.exists():
                return answer.read_text(encoding="utf8")
            time.sleep(0.15)
        raise TimeoutError("No model reply within 120 seconds")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=[*GOALS, "local", "command", "campaign"], required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=780)
    parser.add_argument("--difficulty", choices=["easy", "medium", "hard", "harder"], default="easy")
    parser.add_argument("--seed", type=int)
    parser.add_argument(
        "--map",
        choices=[
            "AcropolisLE",
            "DiscoBloodbathLE",
            "EphemeronLE",
            "ThunderbirdLE",
            "TritonLE",
            "WintersGateLE",
            "WorldofSleepersLE",
        ],
        default="AcropolisLE",
    )
    parser.add_argument("--tactical-plans", action="store_true")
    parser.add_argument("--combined-arms", choices=["local", "steady", "tech", "tactics", "campaign"], default="")
    parser.add_argument("--opponent", choices=["terran", "zerg", "protoss"], default="zerg")
    parser.add_argument("--opening-history", type=Path)
    parser.add_argument("--relay-model")
    parser.add_argument("--gguf", type=Path)
    parser.add_argument("--llama-server", type=Path)
    parser.add_argument("--realtime", action="store_true")
    parser.add_argument("--field-review", action="store_true")
    parser.add_argument("--dynamic", action="store_true")
    args = parser.parse_args()
    if args.combined_arms and (
        not args.tactical_plans or (args.combined_arms in {"campaign", "tech", "tactics"}) != (args.case == "campaign")
    ):
        parser.error("combined arms requires matched tactical scenarios")
    if args.tactical_plans and (not args.dynamic or args.case not in {"local", "campaign"}):
        parser.error("tactical plan comparison requires --dynamic and local or campaign")
    if not 380 <= args.seconds <= 1800:
        parser.error("choose a game duration between 380 and 1800 seconds")
    if args.seed is not None and not 0 <= args.seed <= 2147483647:
        parser.error("choose a seed between 0 and 2147483647")
    client: Any = None
    if args.gguf or args.llama_server:
        if (
            not args.gguf
            or not args.llama_server
            or args.relay_model
            or args.case != "campaign"
            or args.combined_arms not in {"tech", "tactics", "campaign"}
        ):
            parser.error("Use both local model arguments for a combined-arms campaign without a relay")
    elif args.case != "local":
        if not args.relay_model and not os.environ.get("OPENAI_API_KEY"):
            parser.error("Set OPENAI_API_KEY or connect a model relay")
        client = FileExchange(args.out, args.relay_model) if args.relay_model else OpenAICompatibleLLMClient()
    if args.opening_history:
        if not args.opening_history.is_dir():
            parser.error("choose a directory containing completed match logs")
        os.environ["SC2_OPENING_HISTORY"] = str(args.opening_history)
    args.out.mkdir(parents=True, exist_ok=False)
    if args.gguf:
        from tools.llama_match import LocalClassifier, server

        exe = args.llama_server.resolve(strict=True)
        model = args.gguf.resolve(strict=True)
        with server(exe, model) as ask:
            local = LocalClassifier(args.out, exe, model, ask)
            status = play_case(args, local)
            local.receipts()
            return status
    return play_case(args, client)


def play_case(args: argparse.Namespace, client: Any) -> int:
    return Match(
        args.out,
        args.case,
        client,
        args.seconds,
        args.difficulty,
        args.realtime,
        args.field_review,
        args.seed,
        args.dynamic,
        args.map,
        args.tactical_plans,
        args.combined_arms,
        args.opponent,
    ).play()


if __name__ == "__main__":
    raise SystemExit(main())
