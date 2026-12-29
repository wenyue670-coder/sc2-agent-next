"""Translate a final P2.7 draft into a bounded P1 transaction or one existing P0 mission."""

from __future__ import annotations

import re
from copy import deepcopy
from uuid import uuid4

from planning.decision_context import ContextError

NUMBERS = {"一": 1, "两": 2, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def seconds(value: str) -> int:
    if value == "半分钟":
        return 30
    match = re.fullmatch(
        r"([1-9][0-9]{0,2}|[一二两三四五六七八九]|[二三四五六七八九]?十[一二三四五六七八九]?)(秒钟?|分钟)", value
    )
    if not match:
        raise ContextError("没有可验证的结束时间。请改用明确的秒数或分钟数。")
    num, unit = match.groups()
    if "十" in num:
        a, b = num.split("十")
        n = NUMBERS.get(a, 1) * 10 + NUMBERS.get(b, 0)
    else:
        n = int(num) if num.isdecimal() else NUMBERS[num]
    return n * (60 if unit == "分钟" else 1)


def translate(data: dict, now: float) -> list[dict]:
    if data["status"] != "review" or not data["draft_id"] or data.get("phase") != "final" or data["issues"]:
        raise ContextError("只有完成核对的草案可以确认。")
    result = []
    for op in data["operations"]:
        verb = op[0]
        if verb == "open":
            from planning.directive_conditions import validate_open

            spec = validate_open(op, data["original"])
            if spec["terms"]:
                # A live side task requires an independent opportunity check.
                # It must never be promoted into an unconditional assignment.
                raise ContextError("已识别附带任务，当前不能自动核实执行条件。请单独确认主任务。")
            limits = {key: True for key in ("wait_signal", "low_loss") if spec[key]}
            goals = op[1]
            # These are explicit assignments in the proposal. An omitted goal grants no attack rights.
            plan = {}
            if "压" in goals or "守" in goals:
                plan["主"] = "压" if "压" in goals else "家"
            if "侦" in goals:
                plan["甲"] = "探"
            if "守" in goals:
                plan["乙"] = "工"
            if "经" in goals:
                plan["运营"] = "采"
            if not plan:
                raise ContextError("没有可分配的开局目标。")
            result.append(dict(cmd="open", name="开局·" + goals, plan=plan, text=data["original"], **limits))
        elif verb in {"take", "give"} and op[1] == "选中":
            if not data["selected"]:
                raise ContextError("没有有效选区。")
            result.append(dict(cmd="claim" if verb == "take" else "release", refs=list(data["selected"])))
        elif verb in {"pause", "resume", "take", "give", "cancel"}:
            result.append(dict(cmd=verb, team=op[1]))
        elif verb == "edit":
            result.append(dict(cmd=verb, team=op[1], action=op[2], text=data["original"]))
        elif verb == "temp":
            result.append(dict(cmd="insert", team=op[1], action=op[2], until=now + seconds(op[3])))
        elif verb == "run":
            result.append(dict(cmd=verb, name=op[1]))
        else:
            raise ContextError("该请求只能预览，不能直接写入本局。")
    if not result:
        raise ContextError("未找到可确认的任务。")
    return result


class DirectiveCoordinator:
    """Internal, called with the pipeline mutex held. Never accepts client-authored operations."""

    def __init__(self, p):
        self.p = p
        self.session = p.control.session_id
        self.port = p.port
        self.observer = p.control.directives
        self.receipts = p.control.receipts
        self.epoch = max(1, self.receipts.epoch) if self.receipts else 0
        self.missions = set()
        self.last_mission = None

    @property
    def store(self):
        return self.p.control.directives.store

    def current(self):
        p = self.p
        observer = p.control.directives
        if self.session != p.control.session_id or p.port is None or p.port.last_result or observer is None:
            raise ContextError("该对局已经结束或切换。")
        if p.port is not self.port or observer is not self.observer or p.control.receipts is not self.receipts:
            raise ContextError("本局端口或回执来源已更换。")
        if (
            not self.receipts
            or self.receipts.fault
            or self.receipts.session != self.session
            or self.receipts.epoch != self.epoch
        ):
            raise ContextError("执行回执当前不可用。")
        observer.publish(p)
        s = observer.store
        w = p._last_enriched
        if (
            observer.fault
            or s.ended
            or s.session_id != self.session
            or w is None
            or s.seq != w.seq
            or s.now != w.game_time
        ):
            raise ContextError("指挥快照已失效。")
        return s

    def commit(self, changes, version):
        active = self.current()
        if active.version != version:
            raise ContextError("任务已更新，请重新核对。")
        # Stage the full group. A later invalid member must not commit an earlier take/insert.
        stage = deepcopy(active)
        group = uuid4().hex
        for i, item in enumerate(changes):
            cmd = item["cmd"]
            if cmd in {"claim", "release", "bind"} and not set(item["refs"]) <= set(stage.alive or ()):
                raise ContextError("人员不在本局当前可用名单。")
            if cmd in {"claim", "release"}:
                stage.personal_control(item["refs"], cmd == "claim")
                continue
            response = stage.apply(
                dict(
                    session_id=self.session,
                    basis=stage.version,
                    event_id=f"{group}-{i}",
                    payload=item,
                    source="player",
                    confirmed=True,
                )
            )
            if not response["ok"]:
                raise ContextError("整组任务已拒绝，原因是 " + response["error"])
        for item in changes:
            if item["cmd"] == "bind":
                self.p.directive_permit.bind(item["team"], item["refs"])
        self.p.control.directives.store = stage
        self.p.control.directives.publish(self.p)
        return dict(
            ok=True,
            kind="directives",
            version=stage.version,
            goal_id=stage.goal_id,
            assignments=stage.view(),
            accepted=deepcopy(changes),
            memory_write=True,
            orders_submitted=False,
        )

    def execute(self, mission, context, identifier):
        p = self.p
        self.current()
        runner = p.control.runner
        if runner.active:
            raise ContextError("当前的生产任务尚未结束。")
        if p.config.race != "terran" or p.control.revision != context.revision:
            raise ContextError("生产条件已变化。")
        # Use the existing idempotency and mission progress machinery, including old production.
        self.missions.add(identifier)
        self.last_mission = identifier
        result = p.runtime_handler(
            dict(
                op="execute_plan",
                session_id=self.session,
                revision=context.revision,
                plan_id=identifier,
                race=p.config.race,
                observed_at=context.game_time,
                mission=mission.model_dump(exclude_none=True),
            )
        )
        return dict(result, kind="production", memory_write=False)

    def signal(self, plan_id, op):
        self.current()
        runner = self.p.control.runner
        if (
            op not in {"continue_plan", "cancel_plan"}
            or plan_id not in self.missions
            or runner.plan_id != plan_id
            or not runner.active
        ):
            raise ContextError("未找到本 Agent 正在执行的对应生产任务。")
        return self.p.runtime_handler(dict(op=op, session_id=self.session, plan_id=plan_id))
