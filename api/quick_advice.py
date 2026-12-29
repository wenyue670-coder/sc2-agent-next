"""One read-only background consultation per cockpit, independent of the game tick."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock, Thread
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request

from api.live_payload import state_payload
from api.session_guard import game_id
from planning.battlefield import brief

QUESTION = re.compile(
    r"如何收尾|怎么收尾|侦察哪里|去哪里侦察|该打哪里|下一目标|下一个目标|部队卡在哪|滞留部队怎么处理|怎么办|怎么打|怎么做|怎么调整|瓶颈|什么建议|局势如何|战况如何|该不该|应该做什么|预测一下|会不会卡人口|接下来做什么"
)
MAX_SECONDS = 35


def _capacity(state: dict[str, Any]) -> tuple[int, int, int, int]:
    players = state.get("players") or {}
    me = players.get("0") or players.get(0) or {}
    bars = [
        b
        for b in state.get("buildings", [])
        if b.get("owner") == 0 and b.get("type_ref") == "terran/barracks" and (b.get("progress") or 0) >= 1
    ]
    busy = sum(bool((b.get("production") or {}).get("queue")) for b in bars)
    return int(me.get("supply_used", 0)), int(me.get("supply_cap", 0)), len(bars), len(bars) - busy


def options(state: dict[str, Any]) -> dict[str, str]:
    """Only supported claims can be ranked. Neither the text nor the IDs are orders."""
    facts = state.get("battlefield") or {}
    forecast = state.get("forecast") or {}
    used, cap, bars, idle = _capacity(state)
    stages = {t.get("stage") for t in facts.get("tactics", []) if t.get("status") == "RUNNING"}
    choices = {}
    if facts.get("near_base") or forecast.get("inbound") or forecast.get("early_defense"):
        choices["defend"] = "基地方向有敌情，先检查防线，暂缓外派增援"
    if "retreat" in stages:
        choices["retreat"] = "部队正在撤退，等主力脱离交战并重新集结再推进"
    if cap >= 200 and used >= 200:
        choices["limit"] = "已达人口上限，先整编现有兵力"
    elif cap and cap < 200 and (cap - used <= 2 or forecast.get("supply_eta") is not None):
        if forecast.get("depot_eta") is not None:
            choices["pending"] = "已有补给站在建，先等完工再检查人口"
        else:
            choices["supply"] = "人口有压力，先核对已有订单再补人口"
    if (facts.get("change") or {}).get("army", 0) <= -3:
        choices["loss"] = "近期兵力净减少，先集结增援再推进"
    if "regroup" in stages:
        choices["regroup"] = "部队正在重组，集结后再判断能否推进"
    ops = forecast.get("operations") or {}
    finish = ops.get("endgame") or {}
    if finish.get("groups") and not choices.get("defend"):
        choices["finish"] = "已有小队集火可见建筑，保持掩护并确认目标血量变化，失去视野后重新核查"
    if finish.get("checking") and not choices.get("defend"):
        choices["sweep"] = "部队正在分路核查，等侦察结果再决定主力转向"
    if ops.get("reinforcing"):
        choices["join"] = "增援还在途中，先核对是否合流，避免把在途单位计入前线战力"
    if ops.get("lagging"):
        choices["rally"] = "部分步兵与主力脱节，先查看归队路线再判断前线兵力"
    if ops.get("visible") and not choices.get("defend"):
        choices["objective"] = "已有可见敌方建筑，先核对守军和主攻路线，避免追逐零散单位"
    elif ops.get("remembered"):
        choices["recheck"] = "部分建筑只剩历史位置，先恢复视野再确认目标"
    elif ops.get("scouting"):
        choices["probe"] = "侦察兵已出发，等待新视野再决定主力方向"
    if forecast.get("check_progress"):
        choices["verify"] = "先核查推进是否受阻，重新侦察残余建筑位置"
    if bars and not idle:
        choices["queue"] = "兵营都在生产，等队列腾空再安排增援"
    if not facts.get("enemy") and not (ops.get("scouting") or ops.get("visible") or ops.get("remembered")):
        choices["scout"] = "暂无可见敌军，先侦察推进路线"
    elif facts.get("enemy"):
        choices["check"] = "前方有可见敌军，先核对可用兵力与敌方位置"
    if idle and cap > used and not {"defend", "supply", "pending", "finish", "sweep"}.intersection(choices):
        choices["reinforce"] = "有空闲兵营，核对资源和已有订单后可小批增援"
    return choices


def current(state: dict[str, Any]) -> str:
    facts = state.get("battlefield") or {}
    forecast = state.get("forecast") or {}
    used, cap, bars, idle = _capacity(state)
    lines = [f"{int(state.get('game_time', 0))} 秒 · 人口 {used}/{cap}，战斗单位 {facts.get('army', '未知')}。"]
    if bars:
        lines.append(f"{bars} 座兵营，空闲 {idle} 座。")
    if forecast.get("summary"):
        lines.append(forecast["summary"] + "。")
    lines.append(next(iter(options(state).values())) + "。")
    return "".join(lines)


def _basis(state: dict[str, Any]) -> tuple[Any, ...]:
    facts = state.get("battlefield") or {}
    forecast = state.get("forecast") or {}
    task = state.get("mission") or {}
    players = state.get("players") or {}
    me = players.get("0") or players.get(0) or {}
    return (
        state.get("control_revision"),
        task.get("plan_id"),
        task.get("index"),
        task.get("status"),
        [(t.get("stage"), t.get("status")) for t in facts.get("tactics", [])],
        bool(facts.get("near_base")),
        bool(forecast.get("inbound")),
        bool(forecast.get("check_progress")),
        bool(facts.get("enemy")),
        (facts.get("change") or {}).get("army", 0) <= -3,
        me.get("supply_cap", 0) - me.get("supply_used", 0) <= 2,
    )


def consult(client: Any, state: dict[str, Any], history: str, question: str) -> str:
    choices = options(state)
    focus = ""
    if "收尾" in question and (state.get("forecast") or {}).get("operations"):
        focus = "收尾时先看主力阶段与目标情报。检查可见建筑、旧址、增援和归队情况，区分等待集结与缺兵。空闲兵营只说明能生产，不能单独证明需要补兵。"
    prompt = (
        "SC2 实时战术决策。结合问题、偏好和战局，选择最关键的瓶颈及下一步。"
        "只能从下列候选选一到两项，按优先级排列。若有 defend 必须排第一。视野外未知，预测有误差。"
        '只返回 JSON，例如 {"priorities":["候选键"]}。禁止其他字段。'
        + focus
        + "\n"
        + brief(state)
        + history
        + "\n玩家咨询 "
        + json.dumps(question, ensure_ascii=False)
        + "\n候选 "
        + json.dumps(choices, ensure_ascii=False)
    )
    raw = client.complete(prompt).strip()
    data = json.loads(raw.removeprefix("```json").removesuffix("```").strip())
    if not isinstance(data, dict) or set(data) != {"priorities"}:
        return ""
    keys = data["priorities"]
    if not (isinstance(keys, list) and 1 <= len(keys) <= 2 and all(isinstance(k, str) and k in choices for k in keys)):
        return ""
    if "defend" in choices and keys[0] != "defend":
        return ""
    return " → ".join(choices[k] for k in dict.fromkeys(keys))


@dataclass
class Job:
    key: str
    sid: str
    generation: int
    question: str
    at: float
    started: float
    basis: tuple[Any, ...]
    review: bool
    result: str | None = None


class QuickAdvice:
    def __init__(self, app: FastAPI, dialogue: Any, secret: re.Pattern[str]):
        self.dialogue = dialogue
        self.secret = secret
        self.job: Job | None = None
        self.lock = Lock()

        @app.get("/api/advice/{key}")
        def advice(key: str, request: Request) -> dict[str, Any]:
            return self.poll(key, request.headers.get("x-sc2-session", ""))

    def submit(
        self,
        state: dict[str, Any],
        generation: int,
        question: str,
        review: bool,
        reply: str,
        compute: Callable[[], str],
    ) -> dict[str, Any]:
        result: dict[str, Any] = {"action": "chat", "ok": True, "reply": reply}
        sid = state["session_id"]
        if not self.dialogue.client:
            return result
        with self.lock:
            prior = self.job
            if prior and prior.result is None:
                if (prior.sid, prior.generation, prior.question) == (sid, generation, question):
                    result["advice_id"] = prior.key
                else:
                    result["reply"] += "\n模型正在处理上一条咨询，本次仅显示本地判断。"
                return result
            job = Job(
                uuid4().hex, sid, generation, question, state.get("game_time", 0), monotonic(), _basis(state), review
            )
            self.job = job

        def run() -> None:
            try:
                note = compute().strip()
                if not note or self.secret.search(note) or sid in note or note.startswith(("{", "[", "```")):
                    note = ""
            except Exception:
                note = ""
            with self.lock:
                job.result = note

        Thread(target=run, daemon=True, name="sc2-advice").start()
        result.update(advice_id=job.key, reply=reply + "\n模型正在补充分析。")
        return result

    def poll(self, key: str, sid: str) -> dict[str, Any]:
        ignored = {"status": "expired"}
        with self.lock:
            job = self.job
            if not job or not sid or job.key != key or job.sid != sid:
                return ignored
            note = job.result
        p = self.dialogue.p
        state = state_payload(p)
        age = state.get("game_time", 0) - job.at
        if (
            not self.dialogue.valid(sid, job.generation)
            or game_id(p) != sid
            or state.get("session_id") != sid
            or state.get("result")
            or age < 0
        ):
            return ignored
        if age > MAX_SECONDS or monotonic() - job.started > 45:
            return {"status": "stale", "reply": "模型回复超时。" + current(state)}
        if note is None:
            return {"status": "pending"}
        if not note:
            return {"status": "unavailable", "reply": "未获得可用的模型建议，保留本地判断。"}
        if not job.review and (
            job.basis != _basis(state) or not set(note.split(" → ")).issubset(options(state).values())
        ):
            return {"status": "stale", "reply": "局势已变化，已丢弃旧建议。" + current(state)}
        label = "历史复盘" if job.review else "模型建议"
        return {"status": "ready", "reply": f"{label}（依据 {int(job.at)} 秒快照） · " + note}
