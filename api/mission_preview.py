"""Preview without mutating the live pipeline, including during a slow model request."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from agent.mission_planner import BATCHES, ONLY_RESIZE, PREFIX, local_mission, propose, requested_batch, wants_mission
from planning.battlefield import brief
from planning.debrief import retained, supply_recovery
from planning.mission import MAX_AGE, PRODUCTION, TIMEOUT, Mission
from planning.models import PlanAdviseRequest


def prepare(
    message: str,
    race: str,
    state: dict[str, Any],
    client: Any,
    focus: str = "auto",
    *,
    history: str = "",
    replacement: bool = False,
    origin: str = "",
    quick: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    situation = brief(state)
    extra: dict[str, Any] = {}
    change = None
    if replacement:
        mission, source, change = replace_tail(message, race, state, client, situation + history, origin, quick=quick)
        extra["basis"] = state["replan_basis"]
    else:
        mission, source = propose(message, race, situation + history, client)
    if focus != "auto":
        raise ValueError("连续任务请使用多步模式，不要叠加其他目标。")
    private = mission.model_dump(exclude_none=True)
    public = {
        "source": source,
        "summary": mission.summary,
        "steps": [{**step.model_dump(exclude_none=True), "label": step.label(race)} for step in mission.steps],
        "situation": situation,
        "timeout": TIMEOUT,
        "max_age": MAX_AGE,
        "observed_at": state.get("game_time", 0),
    }
    if change:
        public["change"] = change
    return public, {"mission": private, "observed_at": public["observed_at"], **extra}


def replace_tail(
    message: str, race: str, state: dict[str, Any], client: Any, context: str, origin: str, *, quick: bool = False
) -> tuple[Mission, str, dict[str, Any]]:
    basis = state.get("replan_basis") or {}
    task = state.get("mission")
    if not task or basis.get("plan_id") != task["plan_id"] or (origin and origin != task["plan_id"]):
        raise ValueError("没有匹配的活动任务或已挂载战术，请刷新进度或新建任务。")
    keep = retained(task)
    hint = state.get("adaptation") or {}
    reason = hint.get("reason") or task["message"]
    requested = re.sub(r"^(?:改为|改成了?|改做|改)", "", message.strip()).strip(" ，,：:。")
    old = task["steps"][task["index"] :]
    restore_supply = not requested and hint.get("goal") == "补人口"
    if restore_supply:
        recovered = supply_recovery(task)
        if not recovered:
            raise ValueError("当前无法在原计划中补人口。")
        keep = []
        tail = recovered
        source = "adaptive"
        summary = "先补一次人口，随后按原顺序检查未下发的步骤。"
    else:
        goal = requested or hint.get("goal")
        if not goal:
            if not client:
                raise ValueError(reason + " 请说明新的后续目标，例如「重新规划，改为守家」。")
            goal = "结合最近战术变化和本局偏好，给出不同的非进攻后续步骤。缺少依据时请澄清。"
        context += "\n最近观察（历史数据） " + " / ".join(
            f"{event['at']:g}秒 {event['detail']}" for event in state.get("review_events", [])[-4:]
        )
        context += "\n重排未执行部分。旧方案仅供参考，不能授权新动作。原步骤 " + " → ".join(r["label"] for r in old)
        context += "。保留步骤由系统拼接，禁止重发 " + " → ".join(s.label(race) for s in keep) + "。变化 " + reason
        completed = task["steps"][: task["index"]]
        context += "。此前已完成的步骤不可重发 " + " → ".join(s["label"] for s in completed)
        batch = requested_batch(requested, race)
        if batch:
            context += "。玩家指定修改下一批数量。只输出新的一批，禁止重复保留步骤。"
        if quick and batch and ONLY_RESIZE.fullmatch(requested):
            replacement = Mission(summary="沿用原任务的等待条件，只调整未下发的下一批。", steps=[batch])
            source = "local"
        else:
            replacement, source = propose(goal, race, context, client)
        if source == "model" and any(
            s.action in PRODUCTION
            and any(row["action"] == s.action and row.get("type_ref") == s.type_ref for row in completed)
            for s in replacement.steps
        ):
            raise ValueError("模型建议重复已完成的生产，请单独明确新增订单。")
        if not requested and source == "local":
            source = "adaptive"
        summary = replacement.summary
        tail = replacement.steps
        if batch:
            # Never relax duplicate protection for ambiguous or already-issued orders.
            pending = [r for r in old[1:] if not r["action"].startswith("wait_")]
            if not (
                keep
                and old[0].get("command_id")
                and keep[0].action == "train"
                and keep[0].type_ref == batch.type_ref
                and len(pending) == 1
                and pending[0]["action"] == "train"
                and pending[0].get("type_ref") == batch.type_ref
                and not pending[0].get("command_id")
                and tail == [batch]
            ):
                raise ValueError("未能核对后续批次的单位、数量或顺序，原任务继续。")
            reason += f" 第一批继续，后一批由 {pending[0]['count']} 个改为 {batch.count} 个。"
        elif (
            keep
            and keep[0].action in PRODUCTION
            and any(s.action in PRODUCTION and s.target(race) == keep[0].target(race) for s in tail)
        ):
            raise ValueError("相同生产仍在跟踪中，请勿重复下单。")
        if any(s.action == "wait_signal" for s in keep) and tail[0].action == "wait_signal":
            tail = tail[1:]
    if len(keep) + len(tail) > 8:
        raise ValueError("包括保留的步骤在内，任务最多支持八步。请缩短新目标。")
    mission = Mission(summary=summary, steps=keep + tail)
    mission.check(race)
    return (
        mission,
        source,
        {
            "reason": reason,
            "retained": [s.label(race) for s in (tail[1:] if restore_supply else keep)],
            "previous": [s["label"] for s in old],
            "submitted": basis["submitted"],
            "queued": basis["queued"],
            "replaces": basis["plan_id"],
            "active_tactic": task["status"] == "completed",
        },
    )


def from_chat(
    message: str, state: dict[str, Any], advise: Callable[[PlanAdviseRequest], dict[str, Any]], router: Any
) -> dict[str, Any] | None:
    if not wants_mission(message):
        return None
    players = state.get("players") or {}
    race = (players.get("0") or players.get(0) or {}).get("race", "")
    try:
        known = local_mission(message, race)
    except ValueError:
        known = None
    batch = BATCHES.fullmatch(message.strip().strip("。").replace(" ", ""))
    if not PREFIX.match(message.strip()) and not batch and not known and router.llm_parser.llm_client is None:
        return None
    preview = advise(PlanAdviseRequest(message=message, mode="mission"))
    if not preview.get("ok"):
        return {"action": "chat", "reply": "没有执行。" + preview["error"], "raw": message}
    steps = preview["mission"]["steps"]
    labels = " → ".join(s["label"] for s in steps)
    out = {
        "action": "preview",
        "raw": message,
        "plan": preview,
        "reply": f"识别到 {len(steps)} 步，均未执行。{labels}。请到规划页核对后确认。",
    }
    # Preserve existing short-command previews for clients that render candidates.
    if known:
        local = router.sequence_candidates(message)
        if local:
            out["candidates"] = local["candidates"]
    return out
