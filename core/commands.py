"""Runtime command surface (A3), extracted from core.live_pipeline.

The synchronized pipeline methods delegate to this service."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from core.command_dependencies import CommandDependencies
from core.execution_receipts import observe
from core.macro_queue import MACRO_COUNT_CAP
from core.player_control import PlayerControl
from core.retreat import retreat_now
from core.service_context import CommandContext
from core.user_orders import submit_user_order
from game import Point2
from game.events import Intent
from runtime.macro import (
    MacroConfig,
    propose_macro,
    race_air_production_building_type,
    race_army_type,
    race_production_building_type,
    race_supply_types,
    race_town_hall_build_type,
)
from runtime.orders import (
    TrainingPlan,
    UnitOrderPlan,
    plan_attack_move,
    plan_scout,
    plan_structure,
    plan_training,
)
from runtime.tech import explain_chain, missing_prerequisites


class CommandService:
    """Extracted from LivePipeline (A3); holds a live reference to the pipeline."""

    def __init__(self, pipeline: CommandContext, control: PlayerControl | None = None) -> None:
        self.control = control
        self._task: str | None = None
        self.submitted_tasks: set[str] = set()
        self._p: CommandContext = pipeline
        self._dependencies = CommandDependencies()

    def runtime_handler(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert self._p.executor is not None and self._p.groups is not None and self._p.pool is not None
        op = payload.get("op")
        if (
            op in {"execute_plan", "cancel_plan", "continue_plan", "stop_attack", "set_macro", "posture", "campaign"}
            and self.control
        ):
            return self.control.handle(payload)
        previous = self._task
        self._task = payload.get("task_id")
        try:
            return self._dispatch_request(payload)
        finally:
            self._task = previous

    def _dispatch_request(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert self._p.executor is not None and self._p.groups is not None and self._p.pool is not None
        op = payload.get("op")
        if op in {"pause_strategy", "resume_strategy"}:
            instance_id = payload.get("instance_id", self._p.config.strategy_instance_id)
            state = self._p.executor.strategies.get(instance_id)
            if op == "pause_strategy":
                ok = self._p.executor.pause_strategy(instance_id)
            else:
                ok = self._p.executor.resume_strategy(instance_id)
            if ok:
                if self.control:
                    self.control.revision += 1
                verb = "暂停" if op == "pause_strategy" else "恢复"
                return {"ok": True, "instance_id": instance_id, "message": f"好的，已{verb}策略 {instance_id}"}
            if state is None:
                return {
                    "ok": False,
                    "error": f"没有正在运行的策略 {instance_id!r}（先用「前压」「守家」等指令启用一个）",
                }
            wanted = "RUNNING" if op == "pause_strategy" else "PAUSED"
            verb = "暂停" if op == "pause_strategy" else "恢复"
            return {
                "ok": False,
                "error": f"策略 {instance_id!r} 当前状态是 {state.status}，只有 {wanted} 的策略才能{verb}",
                "status": state.status,
            }
        if op == "refill_group":
            group_id = payload.get("group_id", self._p.config.group_id)
            if group_id not in self._p.groups.groups:
                # Reachable from the API before a strategy created its group; a KeyError
                # here would surface as an HTTP 500 instead of an answer.
                return {"ok": False, "error": f"unknown group {group_id!r}"}
            taken = self._p.groups.refill_from_pool(group_id, free_units=self._p.pool.free_units())
            if not taken:
                return {"ok": False, "taken": 0, "error": "没有空闲单位可以补进兵权组"}
            return {"ok": True, "taken": len(taken), "message": f"好的，补了 {len(taken)} 个单位进兵权组"}
        if op == "macro_command":
            command = payload.get("command")
            if self.control and self.control.defer_payment(payload):
                self._enqueue_macro(payload)
                return {"ok": True, "queued": True, "message": "本帧已有生产提交，已排队等待下一帧核对资源。"}
            if command == "expand":
                return self.expand_now()
            # 数量词此前一路被丢掉：玩家说"造三个机枪兵"，执行层只造 1 个。
            requested = max(1, int(payload.get("count", 1) or 1))
            count = min(requested, MACRO_COUNT_CAP)
            result = self._dispatch_macro(command, payload, count)
            if (
                requested > count
                and result.get("ok")
                and command in {"train_unit", "build_production", "build_structure"}
            ):
                self._enqueue_macro({**payload, "count": requested - count})
                # queued_extra is the current batch's remainder. Preserve that public contract.
                waiting = requested - count + int(result.get("queued_extra", count if result.get("queued") else 0))
                result["queued_total"] = waiting
                detail = str(result.get("message", "")) if result.get("queued") else f"已提交 {requested - waiting} 个"
                result["message"] = f"共 {requested} 个，每批最多 {count} 个。{detail}，合计 {waiting} 个已排队。"
            return result
        return {"ok": False, "error": f"unknown runtime op {op!r}"}

    def _dispatch_macro(self, command: Any, payload: dict[str, Any], count: int) -> dict[str, Any]:
        if command == "build_production":
            return self.build_production_now(count)
        if command == "build_air":
            return self.build_air_production_now()
        if command == "build_supply":
            if payload.get("type_ref") and payload["type_ref"] not in race_supply_types(self._p.config.race):
                return {"ok": False, "error": "本局种族不支持该建筑，请用「补人口」。"}
            return self.build_supply_now()
        if command == "research":
            return self.research_now()
        if command == "train_unit":
            return self.train_unit_now(payload.get("type_ref", ""), count)
        if command == "build_structure":
            return self.build_structure_now(str(payload.get("type_ref", "")), count)
        if command == "scout":
            return self.scout_now()
        if command == "attack_move":
            return self.attack_move_now()
        if command == "retreat":
            return retreat_now(self._p, str(payload.get("group_id", self._p.config.group_id)))
        if command == "move_group":
            return self.move_group_now(payload.get("single", False))
        if command == "cancel_production":
            return self.cancel_production(payload.get("unit_refs"))
        return {"ok": False, "error": f"unknown macro command {command!r}"}

    def expand_now(self) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        build_type = race_town_hall_build_type(self._p.config.race)
        townhalls = [b for b in self._p._last_enriched.buildings if b.owner == 0 and b.type_ref == build_type]
        intents = propose_macro(
            self._p._last_enriched,
            self._p.catalog,
            MacroConfig(
                enabled=True,
                race=self._p.config.race,
                worker_target=self._p.config.worker_target,
                army_target=self._p.config.min_marines,
                expansion_target=len(townhalls) + 1,
                expansion_min_workers=0,
            ),
        )
        expand_intents = [i for i in intents if i.kind == "build" and i.type_ref == build_type]
        if not expand_intents:
            self._enqueue_macro({"op": "macro_command", "command": "expand"})
            return {"ok": True, "queued": True, "action": "expand", "message": "已排队：资源/农民就绪后自动扩张"}
        self._submit_macro_intents(expand_intents)
        return {
            "ok": True,
            "intents": len(expand_intents),
            "action": "expand",
            "message": f"好的，去开 {len(expand_intents)} 个新基地",
            "unit_refs": [ref for i in expand_intents for ref in i.unit_refs],
        }

    def build_production_now(self, count: int = 1) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        count = max(1, min(count, MACRO_COUNT_CAP))
        build_type = race_production_building_type(self._p.config.race)
        existing = [b for b in self._p._last_enriched.buildings if b.owner == 0 and b.type_ref == build_type]
        supply_type, _ = race_supply_types(self._p.config.race)
        if supply_type:
            has_supply = any(
                b.type_ref == supply_type
                for b in self._p._last_enriched.buildings
                if b.owner == 0 and (b.progress is None or b.progress >= 1.0)
            )
            if not has_supply:
                self._submit_macro_intents(self._dependencies.supply(self._p))
                self._enqueue_macro({"op": "macro_command", "command": "build_production", "count": count})
                return {
                    "ok": True,
                    "queued": True,
                    "action": "build_production",
                    "message": "先补供给站，再自动建造兵营",
                }
        intents = propose_macro(
            self._p._last_enriched,
            self._p.catalog,
            MacroConfig(
                enabled=True,
                race=self._p.config.race,
                worker_target=self._p.config.worker_target,
                army_target=self._p.config.min_marines,
                production_building_target=len(existing) + count,
                min_workers_for_production=0,
            ),
        )
        build_intents = [i for i in intents if i.kind == "build" and i.type_ref == build_type]
        if not build_intents:
            self._enqueue_macro({"op": "macro_command", "command": "build_production", "count": count})
            return {
                "ok": True,
                "queued": True,
                "action": "build_production",
                "message": "已排队：资源/条件满足后自动建造兵营",
            }
        self._submit_macro_intents(build_intents)
        # 规划器一帧只给得出一座时，剩下的数量必须排队，而不是悄悄吞掉玩家要的数量。
        queued = max(0, count - len(build_intents))
        for _ in range(queued):
            self._enqueue_macro({"op": "macro_command", "command": "build_production"})
        message = f"好的，建造{len(build_intents)}座兵营" + (f"，另外{queued}座已排队" if queued else "")
        return {
            "ok": True,
            "intents": len(build_intents),
            "action": "build_production",
            "queued_extra": queued,
            "message": message,
            "unit_refs": [ref for i in build_intents for ref in i.unit_refs],
        }

    def build_supply_now(self) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        build_type, train_type = race_supply_types(self._p.config.race)
        intents = propose_macro(
            self._p._last_enriched,
            self._p.catalog,
            MacroConfig(
                enabled=True,
                race=self._p.config.race,
                worker_target=self._p.config.worker_target,
                army_target=self._p.config.min_marines,
                supply_buffer=999,
            ),
        )
        supply_types = {t for t in (build_type, train_type) if t}
        supply_intents = [i for i in intents if i.kind in {"build", "train"} and i.type_ref in supply_types]
        if not supply_intents:
            self._enqueue_macro({"op": "macro_command", "command": "build_supply"})
            return {"ok": True, "queued": True, "action": "build_supply", "message": "已排队：条件满足后自动补供给"}
        self._submit_macro_intents(supply_intents)
        return {
            "ok": True,
            "intents": len(supply_intents),
            "action": "build_supply",
            "message": f"好的，补 {len(supply_intents)} 个供给",
            "unit_refs": [ref for i in supply_intents for ref in i.unit_refs],
        }

    def build_air_production_now(self) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        build_type = race_air_production_building_type(self._p.config.race)
        state = self._p._last_enriched
        owned = {b.type_ref for b in state.buildings if b.owner == 0 and (b.progress is None or b.progress >= 1)}
        missing = missing_prerequisites(self._p.catalog, owned | set(state.upgrades), build_type)
        if missing:
            started = self._start_prerequisite(missing[0])
            self._enqueue_macro({"op": "macro_command", "command": "build_air"})
            return {
                "ok": True,
                "queued": True,
                "action": "build_air",
                "message": f"空军建筑已排队：{started.get('message') or started.get('error')}",
            }
        entry, player = self._p.catalog.resolve(build_type), state.players.get(0)
        if (
            player is None
            or player.minerals < int(entry.costs.get("minerals", 0))
            or player.vespene < int(entry.costs.get("vespene", 0))
        ):
            self._enqueue_macro({"op": "macro_command", "command": "build_air"})
            return {"ok": True, "queued": True, "action": "build_air", "message": "空军建筑已排队，等待资源就绪"}
        result = self.build_structure_now(build_type)
        if not result.get("ok"):
            self._enqueue_macro({"op": "macro_command", "command": "build_air"})
            return {
                "ok": True,
                "queued": True,
                "action": "build_air",
                "message": f"等待建筑条件：{result.get('error')}",
            }
        return {**result, "action": "build_air"}

    def train_unit_now(self, type_ref: str, count: int = 1) -> dict[str, Any]:
        """把"该做什么"交给 runtime.orders 决定，这里只负责照着做。

        判断逻辑（前置/资源/人口/变态/产能）是纯的，已经单独测；留在这里的只有副作用：
        提交意图、排队、补前置。
        """
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        # 没点名就造这个种族的基础兵：问回去只在第一次有用，之后就是一堵墙。
        if not type_ref:
            type_ref = race_army_type(self._p.config.race)
        plan = plan_training(self._p.catalog, self._p._last_enriched, type_ref, count)
        requeue = {"op": "macro_command", "command": "train_unit", "type_ref": plan.type_ref, "count": plan.count}

        if plan.kind == "unknown":
            return {"ok": False, "error": plan.error}

        if plan.kind == "prerequisite":
            started = self._start_prerequisite(plan.missing[0])
            self._enqueue_macro(requeue)
            head = explain_chain(self._p.catalog, list(plan.missing[:1]))
            note = "已开始建" + head if started.get("ok") else "暂时开不了工：" + str(started.get("error", ""))
            return {
                "ok": True,
                "queued": True,
                "action": "train_unit",
                "unit": plan.type_ref,
                "missing": list(plan.missing),
                "message": f"{plan.message}{note}，建好会自动接着造。",
            }

        if plan.kind == "unaffordable":
            self._enqueue_macro(requeue)
            return {"ok": True, "queued": True, "action": "train_unit", "unit": plan.type_ref, "message": plan.message}

        if plan.kind == "supply":
            supply_intents = self._dependencies.supply(self._p)
            if supply_intents:
                self._submit_macro_intents(supply_intents)
                supply_note = f"已提交{len(supply_intents)}个补给"
            else:
                supply_note = "等待补给或可执行条件就绪"
            self._enqueue_macro(requeue)
            return {
                "ok": True,
                "queued": True,
                "action": "train_unit",
                "unit": plan.type_ref,
                "message": f"{plan.message}{supply_note}，补上就接着造。",
            }

        if plan.kind == "morph":
            return self._morph_from_mother(plan)

        if plan.kind == "queue":
            for _ in range(plan.count):
                self._enqueue_macro({"op": "macro_command", "command": "train_unit", "type_ref": plan.type_ref})
            return {
                "ok": True,
                "queued": True,
                "action": "train_unit",
                "unit": plan.type_ref,
                "message": plan.message,
            }

        intents = [
            Intent(kind="train", type_ref=plan.type_ref, unit_refs=(ref,), reason="user_macro")
            for ref in plan.producer_refs
        ]
        self._submit_macro_intents(intents)
        # 产能不够就排队，而不是把玩家要的数量悄悄砍成 1。
        for _ in range(plan.count - len(intents)):
            self._enqueue_macro({"op": "macro_command", "command": "train_unit", "type_ref": plan.type_ref})
        return {
            "ok": True,
            "intents": len(intents),
            "action": "train_unit",
            "unit": plan.type_ref,
            "queued_extra": plan.count - len(intents),
            "message": plan.message,
            "unit_refs": list(plan.producer_refs),
        }

    def _morph_from_mother(self, plan: TrainingPlan) -> dict[str, Any]:
        """母体够就变态，不够就先把母体训练出来，然后排队等下一次解析。"""
        assert self._p._last_enriched is not None
        type_ref, display = plan.type_ref, plan.display
        mother_ref, needed, count = plan.mother_ref, plan.mother_needed, plan.count
        try:
            entry = self._p.catalog.resolve(type_ref)
            mother_display = self._p.catalog.resolve(mother_ref).display_name_zh or mother_ref
        except KeyError:
            entry, mother_display = None, mother_ref
        ability = str(getattr(entry, "production_ability", "") or "")
        if ability.startswith("BUILD"):
            # 自动炮塔这种是母体的建造技能，不是变态：老老实实说不支持，
            # 别让玩家以为下过单了。
            return {
                "ok": False,
                "action": "train_unit",
                "unit": type_ref,
                "error": f"{display}是{mother_display}的技能，不是可训练单位，暂不支持用指令下单",
            }
        mothers = [u for u in self._p._last_enriched.units if u.owner == 0 and u.type_ref == mother_ref]
        groups = min(count, len(mothers) // needed) if needed else 0
        if groups >= 1:
            intents = [
                Intent(
                    kind="morph",
                    type_ref=type_ref,
                    unit_refs=tuple(u.unit_ref for u in mothers[i * needed : (i + 1) * needed]),
                    reason="user_macro",
                )
                for i in range(groups)
            ]
            self._submit_macro_intents(intents)
            queued = count - groups
            for _ in range(queued):
                self._enqueue_macro({"op": "macro_command", "command": "train_unit", "type_ref": type_ref, "count": 1})
            message = f"好的，{groups * needed}个{mother_display}变态为{groups}个{display}"
            if queued:
                message += f"，另外{queued}个等母体够了再变"
            return {
                "ok": True,
                "intents": len(intents),
                "action": "morph_unit",
                "unit": type_ref,
                "message": message,
            }
        # 母体不够：先把母体训练出来（母体自己也会走一遍前置解析），再排队等变态。
        pending = self._dependencies.pending(self._p._last_enriched, self._p.catalog, mother_ref)
        pending += sum(
            e["count"]
            for e in self._p._macro_queue.entries()
            if e.get("type_ref") == mother_ref and e.get("command") == "train_unit"
        )
        shortfall = max(0, needed * count - len(mothers) - pending)
        train = self.train_unit_now(mother_ref, shortfall) if shortfall else {"message": "等待已有母体训练完成"}
        self._enqueue_macro({"op": "macro_command", "command": "train_unit", "type_ref": type_ref, "count": count})
        return {
            "ok": True,
            "queued": True,
            "action": "train_unit",
            "unit": type_ref,
            "message": (
                f"{display}要由{mother_display}变态而来：需要{needed * count}个，现在有{len(mothers)}个。"
                f"{train.get('message') or train.get('error') or ''}"
            ),
        }

    def _start_prerequisite(self, ref: str) -> dict[str, Any]:
        return self._dependencies.start_prerequisite(self._p, ref, self.build_structure_now, self._submit_macro_intents)

    def build_structure_now(self, type_ref: str, count: int = 1) -> dict[str, Any]:
        """建造任意建筑。

        此前只有兵营(build_production)和空军建筑(build_air)两个特例；玩家说"造一个工程站"
        只能拿到一句闲聊兜底。瓶颈不在模型听不听得懂，而在系统没有这个动作。
        """
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        plan = plan_structure(
            self._p.catalog,
            self._p._last_enriched,
            race_town_hall_build_type(self._p.config.race),
            type_ref,
            count,
        )
        if not plan.ok:
            return {"ok": False, "error": plan.error}
        intents = [
            Intent(
                kind="build",
                type_ref=plan.type_ref,
                target=Point2(x, y),
                unit_refs=(worker_ref,),
                reason="user_macro",
            )
            for worker_ref, (x, y) in zip(plan.worker_refs, plan.targets, strict=True)
        ]
        self._submit_macro_intents(intents)
        display = plan.display
        queued = max(0, min(count, MACRO_COUNT_CAP) - len(intents))
        if queued:
            self._enqueue_macro(
                {"op": "macro_command", "command": "build_structure", "type_ref": type_ref, "count": queued}
            )
        return {
            "ok": True,
            "intents": len(intents),
            "action": "build_structure",
            "structure": type_ref,
            "queued_extra": queued,
            "message": f"好的，建造{len(intents)}座{display}",
            "unit_refs": [ref for i in intents for ref in i.unit_refs],
        }

    def attack_move_now(self) -> dict[str, Any]:
        """让所有作战单位压向敌方出生点。

        「带兵去打他家」此前只会挂上 bio_push 策略，而策略在 formup 步立刻以
        GROUP_EMPTY 失败——真机实测：57 个兵原地待在 (41,142)，敌方在 (142,33)，
        玩家却只看到一句 "flow_patch"。策略仍然照挂，但话说出口必须有物理后果。
        """
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        plan = plan_attack_move(self._p._last_enriched, (self._p.port.map_geometry or {}).get("start_locations"))
        if not plan.ok:
            return {"ok": False, "error": plan.error}
        return self._submit_user_order("attack", plan)

    def scout_now(self) -> dict[str, Any]:
        """真的派一个农民去敌方出生点。

        以前"侦察"只回一个字符串 look：三局三次，一个农民都没出过门。
        """
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        plan = plan_scout(self._p._last_enriched, (self._p.port.map_geometry or {}).get("start_locations"))
        if not plan.ok:
            return {"ok": False, "error": plan.error}
        return self._submit_user_order("move", plan)

    def _submit_user_order(self, kind: str, plan: UnitOrderPlan) -> dict[str, Any]:
        """侦察与全军压上只差一个意图种类，提交这一段没有必要写两遍。"""
        assert self._p.port is not None and plan.target is not None
        intent = Intent(
            kind=kind,
            type_ref=None,
            target=Point2(plan.target[0], plan.target[1]),
            unit_refs=tuple(plan.unit_refs),
            reason="user",
        )
        submit_user_order(self._p, intent, protect=kind == "move")
        return {
            "ok": True,
            "intents": 1,
            "action": plan.action,
            "units": len(plan.unit_refs),
            "message": plan.message,
            "unit_refs": list(plan.unit_refs),
        }

    def move_group_now(self, single: bool = False) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        assert self._p.groups is not None and self._p.pool is not None
        if self._p.config.group_id in self._p.groups.groups:
            units = self._p.pool.group_units(self._p.config.group_id)
        else:
            units = [u for u in self._p._last_enriched.units if u.owner == 0]
        if not units:
            return {"ok": False, "error": "没有可以移动的单位"}
        if single:
            units = units[:1]
        cx = sum(u.pos.x for u in units) / len(units)
        cy = sum(u.pos.y for u in units) / len(units)
        target = Point2(cx + 10.0, cy + 10.0)
        intents = [
            Intent(kind="move", type_ref=None, target=target, unit_refs=(u.unit_ref,), reason="user_move")
            for u in units
        ]
        self._submit_macro_intents(intents)
        return {
            "ok": True,
            "intents": len(intents),
            "action": "move_group",
            "message": f"好的，{len(intents)} 个单位向前推进",
            "unit_refs": [u.unit_ref for u in units],
        }

    def research_now(self) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        upgrade_ref = {
            "terran": "terran/stimpack",
            "protoss": "protoss/charge",
            "zerg": "zerg/metabolic_boost",
        }.get(self._p.config.race)
        if upgrade_ref is None:
            return {"ok": False, "error": f"no research configured for race {self._p.config.race!r}"}
        intents = propose_macro(
            self._p._last_enriched,
            self._p.catalog,
            MacroConfig(
                enabled=True,
                race=self._p.config.race,
                worker_target=self._p.config.worker_target,
                army_target=self._p.config.min_marines,
            ),
        )
        research_intents = [i for i in intents if i.kind == "research" and i.type_ref == upgrade_ref]
        if not research_intents:
            return {"ok": False, "error": "现在研究不了（缺科技建筑或资源）"}
        self._submit_macro_intents(research_intents)
        display = self._p.catalog.upgrade(upgrade_ref).display_name_zh or upgrade_ref
        return {
            "ok": True,
            "intents": len(research_intents),
            "action": "research",
            "upgrade": upgrade_ref,
            "message": f"好的，开始研究{display}",
            "unit_refs": [ref for i in research_intents for ref in i.unit_refs],
        }

    def cancel_production(self, unit_refs: list[str] | None = None) -> dict[str, Any]:
        if self._p.port is None or self._p._last_enriched is None:
            return {"ok": False, "error": "对局没在运行"}
        if unit_refs is None:
            unit_refs = [
                b.building_ref
                for b in self._p._last_enriched.buildings
                if b.owner == 0 and ((b.progress is not None and b.progress < 1.0) or b.production.get("queue"))
            ]
        if not unit_refs:
            return {"ok": False, "error": "没有可取消的生产"}
        intents = [Intent(kind="cancel", unit_refs=(ref,), reason="rollback") for ref in unit_refs]
        self._submit_macro_intents(intents)
        return {"ok": True, "intents": len(intents), "action": "cancel_production", "unit_refs": unit_refs}

    def _submit_macro_intents(self, intents: list[Intent]) -> None:
        assert self._p.port is not None
        if self._p._last_enriched is not None:
            self._dependencies.record(intents, self._p._last_enriched)
        if self._task and intents:
            self.submitted_tasks.add(self._task)
        if self.control:
            if any(i.kind in {"train", "morph", "build", "research"} for i in intents):
                self.control.paid_frame = self._p._last_enriched
            intents = [replace(i, intent_id=self.control.next_id()) for i in intents]
            if self._task:
                self.control.runner.record(self._task, intents)
        for intent in intents:
            self._p.takeover_detector.register_intent(intent, catalog=self._p.catalog)
        self._p.port.submit_intents(intents)
        observe(self._p, "submitted", "explicit", intents, self._task)
        if self._p.on_intents_submitted is not None:
            self._p.on_intents_submitted(intents)

    def _enqueue_macro(self, payload: dict[str, Any]) -> None:
        if self._task:
            payload = {**payload, "task_id": self._task}
        self._p._macro_queue.enqueue(payload)

    def _try_pending_macro(self) -> None:
        self._p._macro_queue.drain(self.runtime_handler)
