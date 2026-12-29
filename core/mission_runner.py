"""Advance one confirmed mission under the live pipeline lock, never from the model thread."""

from __future__ import annotations

import logging
from typing import Any

from planning.battlefield import base_intruders
from planning.debrief import retained, supply_recovery
from planning.mission import MAX_AGE, PARAMS, PRODUCTION, SUPPLY, TACTICS, TIMEOUT, Mission, Step

log = logging.getLogger(__name__)


class MissionRunner:
    def __init__(self, control: Any) -> None:
        self.control = control
        self.p = control.p
        self.plan_id = ""
        self.status = "idle"
        self.steps: list[Step] = []
        self.rows: list[dict[str, Any]] = []
        self.index = 0
        self.task = ""
        self.revision = 0
        self.message = ""
        self.start_time = 0.0
        self.entry: dict[str, Any] = {}
        self.before: set[str] = set()
        self.submitted = 0
        self.prior_training = 0
        self.intent_ids: set[str] = set()
        self.last_tick: tuple[int, float] | None = None

    @property
    def active(self) -> bool:
        return self.status in {"running", "waiting", "awaiting_signal"}

    def snapshot(self) -> dict[str, Any] | None:
        if not self.plan_id:
            return None
        rows = [dict(row) for row in self.rows]
        message = self.message
        if self.task and self.active:
            # The queue may have dispatched another order since the runner tick.
            row = rows[self.index]
            row.update(submitted=self.submitted, queued=self._queued())
            message = self._progress(row)
            row["detail"] = message
        return {
            "plan_id": self.plan_id,
            "session_id": self.control.session_id,
            "revision": self.entry["original_revision"],
            "index": self.index,
            "replaces": self.entry.get("replaces"),
            "status": self.status,
            "message": message,
            "steps": rows,
        }

    def basis(self) -> dict[str, Any]:
        # Check decision boundaries, not the frame number. Ordinary time passage is fine.
        if not self.active and not (self.status == "completed" and self.steps[-1].action in TACTICS):
            return {}
        state = self.p._last_enriched
        if self.revision != self.control.revision or not state or 0 not in state.players:
            return {}
        me = state.players[0]
        threat = base_intruders(state)
        return {
            "plan_id": self.plan_id,
            "index": self.index,
            "status": self.status,
            "threat": None if threat is None else bool(threat),
            "blocked": bool(me.supply_cap and me.supply_used >= me.supply_cap),
            "army_down": self.control.army_down,
            "supply_possible": bool(
                me.supply_cap < 200
                and not self.p._macro_queue.total()
                and not any(
                    b.owner == 0
                    and b.type_ref == SUPPLY.get(self.p.config.race)
                    and b.progress is not None
                    and b.progress < 1
                    for b in state.buildings
                )
                and not any(
                    u.owner == 0 and u.type_ref == SUPPLY.get(self.p.config.race) and u.progress < 1
                    for u in state.units
                )
            ),
            "marines": min(8, self._available("terran/marine")),
            "escort": bool(self._available("terran/medivac")),
            "submitted": self.submitted if self.task else 0,
            "queued": self._queued() if self.task else 0,
            "observed": self.rows[self.index].get("observed", 0),
            "guards": [
                self._value(s) >= (s.count or 1)
                for s in self.steps
                if s.action.startswith("wait_") and s.action != "wait_signal"
            ],
        }

    def _queued(self) -> int:
        return sum(e.get("count", 1) for e in self.p._macro_queue.entries() if e.get("task_id") == self.task)

    def start(self, body: dict[str, Any]) -> dict[str, Any]:
        replacing = "basis" in body
        if replacing and (not body["basis"] or body["basis"] != self.basis()):
            return {"ok": False, "error": "任务进度、战局或等待条件已变化，请重新预览。"}
        if not replacing and self.active:
            return {"ok": False, "error": "已有连续任务，请先完成或撤销。"}
        current = self.p._last_enriched
        if body["race"] != self.p.config.race or not 0 <= current.game_time - body["observed_at"] <= MAX_AGE:
            return {"ok": False, "error": "战局快照已过期或种族改变，请重新规划。"}
        if self.p.port is None or getattr(self.p.port, "last_result", None):
            return {"ok": False, "error": "当前没有可执行任务的对局。"}
        try:
            mission = Mission.model_validate(body["mission"])
            mission.check(body["race"])
        except ValueError:
            return {"ok": False, "error": "任务校验失败，请重新生成。"}
        strategy = self.p.executor.strategies.get(self.p.config.strategy_instance_id)
        if (
            strategy
            and strategy.status == "RUNNING"
            and strategy.ir.source.get("strategy_id") in {"sustain_push", "bio_push", "worker_rush"}
            and any(s.action == "wait_signal" for s in mission.steps)
        ):
            return {"ok": False, "error": "已有进攻策略正在发令。请先停止进攻，再生成需要手动继续的任务。"}
        previous = self.entry
        carried = None
        if replacing:
            original = self.snapshot() or {}
            prefix = retained(original)
            recovery = (
                body["basis"]["blocked"]
                and body["basis"]["supply_possible"]
                and mission.steps == supply_recovery(original)
            )
            if not recovery and (mission.steps[: len(prefix)] != prefix or len(mission.steps) <= len(prefix)):
                return {"ok": False, "error": "新方案遗漏已有订单或等待条件。"}
            if self.active and self.task:
                carried = dict(self.rows[self.index])
            previous["superseded"] = body["plan_id"]
        self.plan_id = body["plan_id"]
        if not carried:
            self.intent_ids.clear()
            self.task = ""
            self.start_time = current.game_time
        self.steps = mission.steps
        self.revision = self.control.revision
        self.rows = [
            {**s.model_dump(exclude_none=True), "label": s.label(body["race"]), "status": "pending", "detail": ""}
            for s in self.steps
        ]
        self.status = "running"
        self.index = 0
        self.message = "下一帧检查新方案。" if replacing else ""
        self.last_tick = None
        self.entry = {"tasks": [], "original_revision": self.revision, "result": {"ok": False, "status": "unknown"}}
        self.control.plans[self.plan_id] = self.entry
        if replacing:
            self.entry.update(replaces=body["basis"]["plan_id"], tasks=list(previous["tasks"]))
            if "revision" in previous:
                self.entry["revision"] = previous["revision"]
            self.last_tick = self._stamp()
            if carried:
                self.rows[0] = carried
                self.status = "waiting"
                self.message = carried["detail"]
        else:
            self.tick()
        ok = self.status != "failed"
        result: dict[str, Any] = {
            "ok": ok,
            "plan_id": self.plan_id,
            "status": "accepted" if ok else "partial",
            "mission": self.snapshot(),
        }
        if not ok:
            result["error"] = self.message
        self.entry["result"] = result
        return result

    def resume(self, plan_id: str) -> dict[str, Any]:
        if self.plan_id != plan_id or self.status != "awaiting_signal" or self.revision != self.control.revision:
            return {"ok": False, "error": "当前任务没有等待你的确认，或策略已经变化。"}
        self._advance("observed", "已收到你的继续指令。")
        self.last_tick = self._stamp()
        return {"ok": True, "mission": self.snapshot(), "message": "已确认，下一帧重新检查执行条件。"}

    def abort(self, status: str, message: str, *, remove: bool = True) -> None:
        if self.active:
            self.rows[self.index].update(status=status, detail=message)
        self.status = status
        self.message = message
        if remove:
            self.p._macro_queue.cancel_tasks(set(self.entry["tasks"]))

    def stop_attack(self) -> bool:
        if self.active and any(s.action == "push" for s in self.steps[self.index :]):
            self.abort("interrupted", "进攻已叫停，取消该任务后续步骤和等待订单。")
            return True
        return False

    def _stamp(self) -> tuple[int, float]:
        state = self.p._last_enriched
        return (state.seq, state.game_time)

    def tick(self) -> None:
        if not self.active:
            return
        if self.revision != self.control.revision or getattr(self.p.port, "last_result", None):
            self.abort("interrupted", "策略已被更改或对局已结束，后续步骤已停止。")
            return
        if self.intent_ids:
            for error in reversed(getattr(self.p.port, "last_apply_errors", ()) or ()):
                if error.get("intent_id") in self.intent_ids:
                    self.abort(
                        "failed", "游戏拒绝了本任务的一条指令，已停止后续步骤。" + str(error.get("reason", ""))[:180]
                    )
                    return
        if self.last_tick == self._stamp() or self.status == "awaiting_signal":
            return
        self.last_tick = self._stamp()
        if self.p._last_enriched.game_time - self.start_time >= TIMEOUT:
            self.abort("expired", f"本步等待超过 {TIMEOUT} 游戏秒，已移除等待任务。已提交订单可能继续。")
            return
        try:
            self._run(self.steps[self.index])
        except Exception:
            log.exception("mission step failed")
            self.abort("failed", "无法确认步骤结果，停止后续执行，未自动重发。")

    def _advance(self, status: str, message: str) -> None:
        self.rows[self.index].update(status=status, detail=message)
        if self.index + 1 == len(self.steps):
            self.status = "completed"
            self.message = message + " 所有步骤已处理。"
            return
        self.index += 1
        self.status = "running"
        self.message = "下一步将检查执行条件。"
        self.start_time = self.p._last_enriched.game_time
        self.task = ""

    def _wait(self, detail: str) -> None:
        self.status = "waiting"
        self.message = detail
        self.rows[self.index].update(status="waiting", detail=detail)

    def _available(self, ref: str) -> int:
        pool = self.p.pool
        group = pool.flow_leased.get(self.p.config.group_id, {})
        return sum(u.type_ref == ref and u.progress >= 1 for units in (pool.free, group) for u in units.values())

    def _value(self, s: Step) -> int:
        player = self.p._last_enriched.players[0]
        if s.action == "wait_minerals":
            return int(player.minerals)
        if s.action == "wait_supply":
            return int(player.supply_cap - player.supply_used)
        return self._available(s.type_ref or "")

    def _conditions_still_hold(self) -> bool:
        # Recheck guard steps at dispatch. A signal does not override a failed guard.
        for prev in reversed(self.steps[: self.index]):
            if not prev.action.startswith("wait_"):
                break
            if prev.action == "wait_signal":
                continue
            value = self._value(prev)
            if value < (prev.count or 1):
                self._wait(f"前置条件已变化。{prev.label(self.p.config.race)}，当前 {value}。")
                return False
        return True

    def _run(self, s: Step) -> None:
        if not self.task and not s.action.startswith("wait_") and not self._conditions_still_hold():
            return
        if s.action in PRODUCTION:
            self._produce(s)
        elif s.action in TACTICS:
            self._tactic(s)
        elif s.action == "wait_signal":
            self._wait("等待你点击「继续任务」，不会自动放行。")
            self.status = "awaiting_signal"
        else:
            value = self._value(s)
            if value >= (s.count or 1):
                self._advance("observed", f"已达到条件，当前 {int(value)}。")
            else:
                self._wait(f"当前 {int(value)} / {s.count}，等待战况更新。")

    def _tactic(self, s: Step) -> None:
        p = self.p
        tactic = TACTICS[s.action]
        if tactic == p.config.strategy_ref and p.config.group_type_ref == "terran/scv":
            self.abort("failed", "启动编组指定了工人，不能切换为步兵任务。")
            return
        if s.action == "push":
            threat = base_intruders(p._last_enriched)
            if threat is None or threat:
                self._wait("基地附近出现敌军或基地位置未知，暂缓前压。")
                return
            infantry = self._available("terran/marine")
            ships = self._available("terran/medivac")
            if infantry < 8 or ships < 1:
                self._wait(f"可调配枪兵 {infantry}/8，医疗运输机 {ships}/1，暂缓前压。")
                return
        elif not self._available("terran/marine"):
            self._wait("尚无可调配的枪兵，不会征用工人。")
            return
        result = p.apply_patch(
            {
                "op": "attach_strategy",
                "instance_id": p.config.strategy_instance_id,
                "strategy_ref": tactic,
                "bindings": {"main": p.config.group_id},
                "params": dict(PARAMS[tactic]),
            }
        )
        if not result.ok:
            self.abort("failed", "战术未能挂载。" + "、".join(result.errors))
            return
        self.revision = self.control.revision
        self.entry["revision"] = self.revision
        self._advance("activated", "已挂载战术，后续交由战术执行器控制。")

    def _refs(self, *, complete: bool) -> set[str]:
        target = self.steps[self.index].target(self.p.config.race)
        state = self.p._last_enriched
        refs = {
            u.unit_ref
            for u in state.units
            if u.owner == 0 and u.type_ref == target and (not complete or u.progress >= 1)
        }
        refs.update(
            b.building_ref
            for b in state.buildings
            if b.owner == 0 and b.type_ref == target and (not complete or b.progress is None or b.progress >= 1)
        )
        return refs

    def record(self, task_id: str, intents: list[Any]) -> None:
        if not self.active or not self.task or task_id != self.task:
            return
        self.intent_ids.update(i.intent_id for i in intents if i.intent_id)
        target = self.steps[self.index].target(self.p.config.race)
        count = sum(i.type_ref == target and i.kind in {"train", "build", "morph"} for i in intents)
        if count and not self.submitted:
            self.before = self._refs(complete=False)
            if self.steps[self.index].action == "train":
                # An older batch may finish while this task is still training.
                ability = self.p.catalog.resolve(target).production_ability
                self.prior_training = sum(
                    order == target or bool(ability and order == ability)
                    for b in self.p._last_enriched.buildings
                    if b.owner == 0
                    for order in b.production.get("queue", ()) or ()
                )
                self.rows[self.index]["prior_training"] = self.prior_training
        self.submitted += count

    @staticmethod
    def _progress(row: dict[str, Any]) -> str:
        note = f"已扣除原队列中的 {row['prior_training']} 个同类订单。" if row.get("prior_training") else ""
        return (
            f"目标 {row.get('count', 1)}，已提交 {row['submitted']}，仍排队 {row['queued']}，观察到新增 {row['observed']}。"
            + note
        )

    def _produce(self, s: Step) -> None:
        needed = s.count or 1
        if not self.task:
            self.task = self.control.next_id()
            self.entry["tasks"].append(self.task)
            self.submitted = 0
            self.prior_training = 0
            self.before = set()
            result = self.p.runtime_handler(
                {"op": "macro_command", "task_id": self.task, **s.order(self.p.config.race)}
            )
            if not result.get("ok"):
                self.abort("failed", str(result.get("error") or "生产未被接受。"))
                return
            self.rows[self.index].update(command_id=self.task, receipt=result.get("message", "已受理。"))
        new = len(self._refs(complete=True) - self.before) if self.submitted else 0
        observed = min(self.submitted, max(0, new - self.prior_training))
        queued = self._queued()
        row = self.rows[self.index]
        row.update(submitted=self.submitted, observed=observed, queued=queued)
        detail = self._progress(row)
        if not queued and self.submitted >= needed and observed >= needed:
            self._advance("observed", detail)
        else:
            self._wait(detail)
