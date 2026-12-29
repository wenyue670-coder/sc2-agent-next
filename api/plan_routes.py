"""Plan previews live in this application. Only the bound pipeline can execute or cancel them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from pydantic import BaseModel, Field

from agent.mission_planner import wants_mission
from api.live_payload import state_payload
from api.mission_preview import prepare
from api.providers import LiveProviders
from core.player_control import failure, request_session
from planning import PlanAdviseRequest, PlanningBuilding, PlanningEngine, PlanningState, PlanningUnit, ProductionAction
from planning.mission import MAX_AGE, PARAMS


class Reference(BaseModel):
    session_id: str = Field(default="", max_length=64)
    plan_id: str = Field(default="", max_length=64)
    revision: int = -1


@dataclass
class Preview:
    payload: dict[str, Any]
    result: dict[str, Any] | None = None
    undo: dict[str, Any] | None = None
    superseded: bool = False


def production_order(action: ProductionAction) -> dict[str, Any]:
    kind = action.type_ref.split("/")[-1]
    if action.action == "train":
        command = "train_unit"
    elif action.action == "build" and kind in {"command_center", "nexus", "hatchery"}:
        command = "expand"
    elif action.action == "build" and kind in {"supply_depot", "pylon", "overlord"}:
        command = "build_supply"
    elif action.action == "build":
        command = "build_structure"
    else:
        raise ValueError("没有对应的生产动作")
    return {"command": command, "type_ref": action.type_ref, "count": action.count}


def install_plans(
    app: FastAPI, p: LiveProviders, engine: PlanningEngine, client: Any = None, dialogue: Any = None
) -> Callable[[PlanAdviseRequest], dict[str, Any]]:
    previews: dict[str, Preview] = {}
    lock = Lock()

    @app.post("/api/plan/advise")
    def advise(req: PlanAdviseRequest) -> dict[str, Any]:
        state = state_payload(p)
        world = planning_state(state)
        sid = state.get("session_id")
        can_execute = bool(
            sid and state.get("running") is not False and not state.get("result") and p.runtime_command_handler
        )
        out: dict[str, Any] = {"ok": True, "preview_only": True}
        if req.mode in {"mission", "replan"} or (can_execute and req.focus == "auto" and wants_mission(req.message)):
            if not can_execute or not sid or state.get("source") in {"fake", "error"}:
                return failure("请先进入真实对局并等待首帧。")
            replacing = req.mode == "replan"
            if request_session.get() not in (None, sid) or (replacing and request_session.get() != sid):
                return failure("重新规划请使用当前对局的重新规划入口。")
            ticket, history = dialogue.begin(sid) if dialogue else (0, "")
            try:
                public, body = prepare(
                    req.message,
                    world.race,
                    state,
                    client,
                    req.focus,
                    history=history,
                    replacement=replacing,
                    origin=req.plan_id,
                    quick=req.quick,
                )
            except ValueError as exc:
                return failure(str(exc))
            current = state_payload(p)
            if (
                current.get("session_id") != sid
                or (dialogue and not dialogue.valid(sid, ticket))
                or (replacing and current.get("replan_basis") != body["basis"])
                or current.get("running") is False
                or current.get("result")
                or current.get("control_revision") != state.get("control_revision")
                or not 0 <= current.get("game_time", 0) - body["observed_at"] <= MAX_AGE
            ):
                return failure("生成期间战局已变化，请重新规划。")
            out["mission"] = public
        else:
            plan = engine.advise(world, focus=req.focus, message=req.message)
            out["proposal"] = plan.model_dump()
            if not can_execute:
                return out
            body = {
                "tactic_ref": plan.tactic_ref,
                "params": dict(PARAMS.get(plan.tactic_ref or "", {})),
                "orders": [production_order(a) for a in plan.production_actions],
            }
        ref = Reference(session_id=sid, plan_id=uuid4().hex, revision=state.get("control_revision", 0))
        body.update(**ref.model_dump(), race=world.race)
        with lock:
            if len(previews) >= 256:
                removable = next(
                    (k for k, v in previews.items() if v.payload["session_id"] != sid or not v.result or v.undo), None
                )
                if removable is None:
                    return failure("本局预览记录已满。")
                del previews[removable]
            previews[ref.plan_id] = Preview(body)
        return {**out, **ref.model_dump(), "preview_only": False}

    @app.post("/api/plan/replan")
    def replan(req: PlanAdviseRequest) -> dict[str, Any]:
        return advise(req.model_copy(update={"mode": "replan"}))

    def run(ref: Reference, cancel: bool) -> dict[str, Any]:
        state = state_payload(p)
        if (
            not ref.plan_id
            or not ref.session_id
            or state.get("session_id") != ref.session_id
            or state.get("running") is False
        ):
            return failure("请先在当前对局生成并选择规划。")
        if p.runtime_command_handler is None:
            return failure("未连接对局。")
        with lock:
            saved = previews.get(ref.plan_id)
            if not saved or saved.superseded or any(saved.payload.get(k) != v for k, v in ref.model_dump().items()):
                return failure("无效或已过期的规划。")
            if saved.undo:
                return saved.undo if cancel else failure("规划已撤销。")
            if not cancel and saved.result:
                return saved.result
            if cancel and not saved.result:
                return failure("这份规划尚未应用。")
            op = "cancel_plan" if cancel else "execute_plan"
            result = p.runtime_command_handler({**saved.payload, "op": op})
            if cancel:
                if result.get("status") in {"cancelled", "partial"}:
                    saved.undo = result
            else:
                saved.result = result
                if result.get("ok") and "basis" in saved.payload:
                    prior = previews.get(saved.payload["basis"]["plan_id"])
                    if prior:
                        prior.superseded = True
            return result

    @app.post("/api/plan/apply")
    def apply(ref: Reference) -> dict[str, Any]:
        return run(ref, False)

    @app.post("/api/plan/rollback")
    def rollback(ref: Reference) -> dict[str, Any]:
        return run(ref, True)

    @app.post("/api/plan/continue")
    def resume(ref: Reference) -> dict[str, Any]:
        if not p.runtime_command_handler or state_payload(p).get("session_id") != ref.session_id:
            return failure("当前对局不可用。")
        with lock:
            saved = previews.get(ref.plan_id)
            if (
                not saved
                or "mission" not in saved.payload
                or not saved.result
                or saved.undo
                or saved.superseded
                or any(saved.payload.get(k) != v for k, v in ref.model_dump().items())
            ):
                return failure("没有对应的已确认任务。")
            return p.runtime_command_handler({**ref.model_dump(), "op": "continue_plan"})

    @app.get("/api/plan/audit")
    def audit() -> dict[str, Any]:
        sid = state_payload(p).get("session_id")
        rows = []
        with lock:
            for plan_id, saved in previews.items():
                if saved.payload["session_id"] != sid or not saved.result:
                    continue
                for step in saved.result.get("applied", []):
                    if step["kind"] != "production":
                        continue
                    result = step["result"]
                    status = result.get("status") or (
                        "rejected" if not result.get("ok") else "waiting" if result.get("queued") else "submitted"
                    )
                    rows.append({**step, "plan_id": plan_id, "initial_status": status, "undo": saved.undo})
        return {"audit_log": rows[-200:]}

    return advise


def planning_state(payload: dict[str, Any]) -> PlanningState:
    player = payload.get("players", {}).get("0") or payload.get("players", {}).get(0, {})
    return PlanningState(
        race=str(player.get("race", "terran")),
        minerals=int(player.get("minerals", 0)),
        vespene=int(player.get("vespene", 0)),
        supply_used=int(player.get("supply_used", 0)),
        supply_cap=int(player.get("supply_cap", 0)),
        units=[
            PlanningUnit(
                type_ref=str(u.get("type_ref", "")),
                x=float((u.get("pos") or {}).get("x", 0.0)),
                y=float((u.get("pos") or {}).get("y", 0.0)),
                owner=int(u.get("owner", 0)),
            )
            for u in payload.get("units", [])
        ],
        buildings=[
            PlanningBuilding(
                type_ref=str(b.get("type_ref", "")),
                x=float(((b.get("placement") or {}).get("tl") or {}).get("x", 0.0)),
                y=float(((b.get("placement") or {}).get("tl") or {}).get("y", 0.0)),
            )
            for b in payload.get("buildings", [])
        ],
    )
