"""One control context per live pipeline, used under its existing reentrant lock."""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any
from uuid import uuid4

from core.action_selection import action_units
from core.campaign import Campaign
from core.directive_store import DirectiveObserver
from core.execution_receipts import ExecutionReceipts, observe
from core.mission_runner import MissionRunner
from planning.battlefield import BattleMemory
from planning.command import DURATION, board, valid
from planning.debrief import TacticalLog, advice
from planning.forecast import Forecast
from planning.openings import opening_history

# A request must never be retargeted to a new child process while it is in flight.
request_session: ContextVar[str | None] = ContextVar("request_session", default=None)


def failure(reason: str) -> dict[str, Any]:
    return {"ok": False, "status": "rejected", "error": reason}


class PlayerControl:
    def __init__(self, pipeline: Any, session_id: str | None = None) -> None:
        self.p = pipeline
        self.session_id = session_id or uuid4().hex
        self.revision = 0
        self.plans: dict[str, dict[str, Any]] = {}
        self.serial = 0
        self.paid_frame: Any = None
        self.memory = BattleMemory()
        self.forecaster = Forecast()
        self.forecast: dict[str, Any] = {}
        self.last_adjustment: tuple[float, str] | None = None
        self.log = TacticalLog()
        self.army_down = False
        self.addon_attempts: dict[str, float] = {}
        self.receipts = ExecutionReceipts() if getattr(pipeline.config, "execution_receipts", False) else None
        self.directives = (
            DirectiveObserver(self.session_id) if getattr(pipeline.config, "directive_shadow", False) else None
        )
        self.runner = MissionRunner(self)
        self.campaign = Campaign(self)
        self.openings = opening_history(pipeline.config)

    def attach_receipts(self, payload: dict[str, Any]) -> None:
        if self.receipts is not None:
            observe(self.p, "attach", payload)

    def telemetry(self) -> dict[str, Any]:
        p = self.p
        excluded = set(p.pool.user_leased)
        for gid, members in p.pool.flow_leased.items():
            if gid != p.config.group_id:
                excluded.update(members)
        facts = self.memory.observe(p._last_enriched, excluded)
        facts["leased"] = len(p.pool.user_leased)
        facts.update(
            macro=p.config.macro_enabled,
            waiting=p._macro_queue.total(),
            tactics=[
                {"name": s.ir.source.get("strategy_id", "unknown"), "stage": s.active_step_id, "status": s.status}
                for s in p.executor.strategies.values()
            ],
        )
        self.army_down = (facts.get("change") or {}).get("army", 0) <= -3
        now = p._last_enriched.game_time
        outlook = dict(self.forecast)
        if player := p._last_enriched.players.get(0):
            self.forecaster.check_push(now, player.minerals, facts, outlook)
        for s in p.executor.strategies.values():
            decision = s.variables.get("_battle", {}).get("decision", {})
            current = s.status == "RUNNING" and decision.get("time") == now
            field = decision.get("field")
            if current and field and s.active_step_id in {"attack", "regroup", "retreat"}:
                visible = decision.get("visible_sites", 0)
                remembered = max(0, decision.get("known_sites", 0) - visible)
                mode = decision.get("objective_status") or ""
                status = (
                    "正在撤退"
                    if s.active_step_id == "retreat"
                    else "正在重组"
                    if s.active_step_id == "regroup"
                    else "回防"
                    if decision.get("reason") == "defend_home"
                    else "接近可见建筑"
                    if field.get("site") == "visible"
                    else "复核建筑旧址"
                    if field.get("site") == "memory"
                    else "搜索未确认区域"
                    if mode.startswith("search_")
                    else "接敌"
                    if decision.get("local_enemy_power")
                    else "推进"
                )
                detail = (
                    f"主力{status}。敌方建筑可见 {visible} 座，另有 {remembered} 处旧情报待复核。"
                    f"主力编组 {field['front']} 人，前往主力的增援 {field['reinforcing']} 人，外出侦察 {field['scouting']} 人，返回基地的侦察兵 {field['returning']} 人，滞后归队 {field['lagging']} 人"
                )
                if s.active_step_id == "retreat":
                    near = len(s.variables.get("_assembly", {}).get("near", ()))
                    detail += f"。集合点附近有 {near} 名后备兵，{decision.get('rallied', 0)} 名撤退成员已到达"
                if field.get("returning"):
                    detail += "。返程侦察兵不加入增援，主力无需等他们合流"
                if field.get("launched"):
                    detail += f"。本策略累计派出侦察 {field['launched']} 次，到点 {field['checked']} 次"
                if (
                    s.active_step_id == "regroup"
                    and decision.get("approach_loss")
                    and decision.get("reason") != "defend_home"
                ):
                    detail += f"。上次前往目标途中损失 {decision['approach_loss']} 人，本次计划集结 {decision['required_wave']} 人"
                finish = decision.get("endgame") or {}
                if finish:
                    detail += (
                        f"。目标周围有 {finish['at_goal']} 名步兵，附近可见 {finish['buildings']} 座敌方建筑。"
                        f"已分派 {finish['focusing']} 人集火 {finish['groups']} 座建筑，{finish['checking']} 人分路搜索"
                    )
                outcomes = field.get("scout_outcomes") or {}
                if outcomes.get("resource"):
                    detail += (
                        f"。资源点侦察 {outcomes['resource']} 次，因威胁折返 {outcomes['threat']} 次。分矿位置仍须确认"
                    )
                outlook["operations"] = {
                    **field,
                    "visible": visible,
                    "remembered": remembered,
                    "status": status,
                    "endgame": finish,
                }
                outlook["summary"] = "。".join(filter(None, [outlook.get("summary"), detail]))
                if decision.get("redirected"):
                    outlook["adjustment"] = (
                        "改查其他可达区域" if mode == "search_stalled_unknown" else "更新主攻目标，核查敌方建筑位置"
                    )
            if current and decision.get("early_defense"):
                outlook["early_defense"] = True
                outlook["adjustment"] = "发现多名可攻击地面的敌人正在逼近，提前转向主基地防守"
        if outlook.get("adjustment"):
            self.last_adjustment = now, outlook["adjustment"]
        if self.last_adjustment and 0 <= now - self.last_adjustment[0] < 4:
            outlook["recent_adjustment"] = f"{self.last_adjustment[0]:.1f} 秒 · " + self.last_adjustment[1]
        strategy = p.executor.strategies.get(p.config.strategy_instance_id)
        task = self.runner.snapshot()
        basis = self.runner.basis()
        return {
            "review_events": self.log.observe(p._last_enriched, facts, task),
            "adaptation": advice(task, basis),
            "replan_basis": basis,
            "session_id": self.session_id,
            "control_revision": self.revision,
            "battlefield": facts,
            "opening_history": dict(self.openings),
            "campaign": self.campaign.latest,
            "command_board": board(strategy, p._last_enriched, p.pool.free, outlook, p.config.macro_enabled),
            "forecast": outlook,
            "mission": task,
        }

    def recent_addon_hosts(self, now: float) -> frozenset[str]:
        self.addon_attempts = {ref: until for ref, until in self.addon_attempts.items() if now < until}
        return frozenset(self.addon_attempts)

    def record_macro(self, intents: list[Any], now: float) -> None:
        self.campaign.submitted(intents, now)
        # Only automatic lab commands consume this cooldown. A busy addon site
        # should not crowd out Marine training at every macro tick.
        for intent in intents:
            if intent.kind == "build" and intent.type_ref in {"terran/barracks_tech_lab", "terran/factory_tech_lab"}:
                for ref in intent.unit_refs:
                    self.addon_attempts[ref] = now + 30

    def production_busy(self) -> bool:
        # The next observation is the earliest time we can verify a free producer
        # and a fresh mineral balance. A batch can already use multiple producers.
        return self.paid_frame is not None and self.paid_frame is self.p._last_enriched

    def defer_payment(self, payload: dict[str, Any]) -> bool:
        return self.production_busy() and payload.get("command") in {
            "train_unit",
            "expand",
            "build_structure",
            "build_air",
            "build_supply",
            "build_production",
            "research",
        }

    def action_units(self, action: dict[str, Any]) -> list[str]:
        return action_units(self.p, action)

    def next_id(self) -> str:
        self.serial += 1
        return f"{self.session_id}:{self.serial}"

    def handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._handle(payload)
        if self.directives is not None:
            self.directives.publish(self.p, stop=payload.get("op") == "stop_attack" and bool(result.get("ok")))
        # Publish command transitions between observations without mutating old snapshots.
        if self.p.latest_state and self.p._last_enriched is not None:
            update = {**self.p.latest_state, **self.telemetry()}
            self.attach_receipts(update)
            with self.p._lock:
                self.p.latest_state = update
        return result

    def _handle(self, payload: dict[str, Any]) -> dict[str, Any]:
        op = payload.get("op")
        if op == "stop_attack":
            interrupted = self.runner.stop_attack()
            instance = self.p.config.strategy_instance_id
            current = self.p.executor.strategies.get(instance)
            if (
                current is None
                or current.ir.source.get("strategy_id") not in {"sustain_push", "bio_push", "worker_rush"}
                or current.status not in {"RUNNING", "PAUSED"}
            ):
                return {
                    "ok": True,
                    "message": self.runner.message if interrupted else "没有正在运行的进攻策略，未向单位发令。",
                }
            if current.status == "RUNNING":
                if not self.p.executor.pause_strategy(instance):
                    return failure("当前无法暂停进攻策略。")
                self.revision += 1
            return {"ok": True, "message": "已暂停进攻策略，先前下达的攻击命令可能继续。", "instance_id": instance}
        if op == "set_macro":
            enabled = payload["enabled"]
            result = self.p.set_macro_enabled(enabled)
            return {**result, "message": "已开启自动运营" if enabled else "已关闭自动运营，手动订单继续。"}
        if payload.get("session_id") != self.session_id or self.p._last_enriched is None:
            return failure("对局已变化，旧方案没有执行。")
        if op == "campaign":
            return self.campaign.handle(payload)
        if op == "posture":
            return self._posture(payload)
        plan_id = payload["plan_id"]
        previous = self.plans.get(plan_id)
        if previous and previous.get("superseded"):
            return failure("任务已由新方案接管。")
        if op == "continue_plan":
            return self.runner.resume(plan_id)
        if op == "cancel_plan":
            if self.runner.plan_id == plan_id and previous and not previous.get("undone"):
                self.runner.abort("cancelled", "已撤销任务，已提交的订单可能继续。", remove=False)
            return self._cancel(plan_id, previous)
        if previous:
            if previous.get("undone"):
                return failure("这份规划已撤销，请重新生成。")
            return previous["result"]
        if payload.get("revision") != self.revision:
            return failure("策略已改变，请重新生成规划。")
        if len(self.plans) >= 256:
            return failure("本局已达到规划记录上限，请使用单条指令。")
        if "mission" in payload:
            return self.runner.start(payload)
        return self._apply(plan_id, payload)

    def _apply(self, plan_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        p = self.p
        tactic = payload.get("tactic_ref")
        if payload["race"] != p.config.race:
            return failure("当前种族与规划不一致。")
        if tactic:
            if tactic not in {"hold_ramp", "bio_push"} or p.config.race != "terran":
                return failure("本局不支持该战术。")
            if tactic == p.config.strategy_ref and p.config.group_type_ref == "terran/scv":
                return failure("启动编组指定了工人，不能作为本次规划的步兵组。")
            if not any(
                u.owner == 0 and u.type_ref == "terran/marine" and u.unit_ref not in p.pool.user_leased
                for u in p._last_enriched.units
            ):
                return failure("当前没有可调配的枪兵，请重新预览。")
        steps = []
        entry: dict[str, Any] = {"result": failure("规划执行中断，未自动重试。"), "tasks": []}
        self.plans[plan_id] = entry
        if tactic:
            patch = {
                "op": "attach_strategy",
                "instance_id": p.config.strategy_instance_id,
                "strategy_ref": tactic,
                "bindings": {"main": p.config.group_id},
                "params": payload["params"],
            }
            edit = p.apply_patch(patch)
            steps.append(
                {"kind": "tactic", "strategy_ref": tactic, "result": {"ok": edit.ok, "error": "、".join(edit.errors)}}
            )
            if not edit.ok:
                entry["result"] = {**failure("战术无法挂载，未追加生产。"), "applied": steps}
                return entry["result"]
            entry["revision"] = self.revision
        for order in payload["orders"]:
            task_id = self.next_id()
            entry["tasks"].append(task_id)
            try:
                result = p.runtime_handler({**order, "op": "macro_command", "task_id": task_id})
            except Exception:
                result = {"ok": False, "status": "unknown", "error": "该项提交结果未知，未自动重试。"}
            steps.append({"kind": "production", "command_id": task_id, "type_ref": order["type_ref"], "result": result})
        count = sum(bool(step["result"].get("ok")) for step in steps)
        ok = bool(steps) and count == len(steps)
        entry["result"] = {
            "ok": ok,
            "plan_id": plan_id,
            "status": "accepted"
            if ok
            else "partial"
            if count
            else ("unknown" if any(s["result"].get("status") == "unknown" for s in steps) else "rejected"),
            "applied": steps,
        }
        if not ok:
            entry["result"]["error"] = f"共 {len(steps)} 项，受理 {count} 项。"
        return entry["result"]

    def _cancel(self, plan_id: str, entry: dict[str, Any] | None) -> dict[str, Any]:
        if entry is None or entry["result"].get("status") == "rejected":
            return failure("本局没有可撤销的对应任务。")
        if entry.get("undone"):
            return entry["undone"]
        p = self.p
        removed = p._macro_queue.cancel_tasks(set(entry["tasks"]))
        details = [f"已取消等待中的 {removed} 个任务"]
        incomplete = False
        if "revision" in entry:
            if entry["revision"] != self.revision:
                incomplete = True
                details.append("策略已变化，保留当前策略")
            else:
                edit = p.apply_patch({"op": "detach_strategy", "instance_id": p.config.strategy_instance_id})
                incomplete = not edit.ok
                details.append("已解除本方案策略，未移动部队" if edit.ok else "策略未能解除")
        if entry["tasks"] and any(task in p._commands.submitted_tasks for task in entry["tasks"]):
            incomplete = True
            details.append("已提交的生产或前置订单仍保留，未确认可取消")
        entry["undone"] = {
            "ok": not incomplete,
            "status": "partial" if incomplete else "cancelled",
            "plan_id": plan_id,
            "cancelled_waiting": removed,
            "message": "。".join(details) + "。",
        }
        return entry["undone"]

    def check_posture(self) -> None:
        self.campaign.update()
        s = self.p.executor.strategies.get(self.p.config.strategy_instance_id)
        order = s.variables.get("_command_posture") if s else None
        if order and (
            s.status != "RUNNING"
            or order["revision"] != self.revision
            or self.forecast.get("inbound")
            or (order["choice"] == "MASS" and not self.p.config.macro_enabled)
        ):
            s.variables.pop("_command_posture", None)

    def _posture(self, draft: dict[str, Any]) -> dict[str, Any]:
        p = self.p
        s = p.executor.strategies.get(p.config.strategy_instance_id)
        if s and draft.get("cancel") and draft["cancel"] == s.variables.get("_command_posture", {}).get("id"):
            del s.variables["_command_posture"]
            self.revision += 1
            return dict(ok=True, status="cancelled", reply="已恢复本地节奏，已发出的订单保留。")
        choice = draft.get("choice")
        now = p._last_enriched.game_time
        state = {
            **(p.latest_state or {}),
            "game_time": now,
            "control_revision": self.revision,
            "command_board": board(s, p._last_enriched, p.pool.free, self.forecast, p.config.macro_enabled),
        }
        if not s or choice not in DURATION or not valid(state, draft):
            return failure("战况已变化或没有可撤销的调整。")
        self.revision += 1
        order = dict(
            id=uuid4().hex[:12],
            choice=choice,
            phase=s.active_step_id,
            since=now,
            until=now + DURATION[choice],
            revision=self.revision,
            target=state["command_board"]["target"],
            evidence=draft["evidence"],
        )
        s.variables["_command_posture"] = order
        return dict(ok=True, status="armed", order=dict(order), reply="调整已启用，实际出动仍需满足现场条件。")
