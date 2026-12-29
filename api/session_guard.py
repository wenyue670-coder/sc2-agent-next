"""Carry a snapshot's game identity through asynchronous ASR and model calls."""

from hashlib import sha256
from threading import Lock
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from api.providers import LiveProviders
from core.player_control import request_session

PREVIEW_PATHS = {
    "/api/directives/preview",
    "/api/directives/revise",
    "/api/directives/check",
    "/api/directives/route",
    "/api/directives/poll",
    "/api/directives/discard",
}
SCOPED = {
    *PREVIEW_PATHS,
    "/api/directives/confirm",
    "/api/command",
    "/api/command/direct",
    "/api/voice",
    "/api/flow/patch",
    "/api/macro",
    "/api/campaign/local",
    "/api/campaign/arbitrate",
    "/api/campaign/preview",
    "/api/campaign/apply",
    "/api/campaign/cancel",
    "/api/posture/preview",
    "/api/posture/apply",
    "/api/posture/cancel",
    "/api/tactics/apply",
    "/api/plan/apply",
    "/api/plan/rollback",
    "/api/plan/continue",
    "/api/plan/replan",
    "/api/memory/clear",
}


def game_id(p: LiveProviders) -> str | None:
    service = p.live_game_service
    state = p.live_state_provider() if p.live_state_provider else (service.state_payload() if service else None)
    if not state or state.get("running") is False or state.get("source") in {"fake", "error"}:
        return None
    sid = state.get("session_id")
    if service and (not service.running or getattr(service, "session_id", sid) != sid):
        return None
    return sid


def install_scope(app: FastAPI, p: LiveProviders) -> None:
    # Reserve before ASR / model dispatch. Lost replies must not cause another write.
    receipts: dict[tuple[str, str], tuple[bytes, Response | None]] = {}
    lock = Lock()

    def reject(reason: str) -> JSONResponse:
        return JSONResponse({"action": "rejected", "ok": False, "error": reason}, status_code=409)

    @app.middleware("http")
    async def session_scope(request: Request, call_next: Any) -> Any:
        if (
            request.method != "POST"
            or request.url.path not in SCOPED
            or (p.live_state_provider is None and p.live_game_service is None)
        ):
            return await call_next(request)
        sid = game_id(p)
        token = request_session.set(sid or "")
        try:
            if (sid and request.headers.get("x-sc2-session") != sid) or (
                not sid and request.url.path not in {"/api/command", "/api/voice"}
            ):
                return reject("对局已变化或尚未就绪，请刷新后重试。")
            key = request.headers.get("x-sc2-request")
            if request.url.path in PREVIEW_PATHS:
                # P2 revalidates the live basis and expiry even for a repeated key.
                if not key or not key.strip() or len(key) > 128:
                    return reject("预览需要有效的请求编号。")
                return await call_next(request)
            if not key or not sid:
                return await call_next(request)
            if len(key) > 128:
                return reject("请求编号过长。")
            stamp = (sid, key)
            digest = sha256(request.url.path.encode() + b"\0" + await request.body()).digest()
            with lock:
                if game_id(p) != sid:
                    return reject("对局已变化。")
                if stamp in receipts:
                    old, reply = receipts[stamp]
                    if old != digest:
                        return reject("同一请求编号不能用于不同指令。")
                    return reply or reject("指令已收到，结果尚未确认，请勿重复下单。")
                if len(receipts) >= 4096:
                    for expired in [s for s in receipts if s[0] != sid]:
                        del receipts[expired]
                    if len(receipts) >= 4096:
                        return reject("本局请求记录已满，无法安全接受更多请求。")
                receipts[stamp] = (digest, None)
            response = await call_next(request)
            body = b"".join([chunk async for chunk in response.body_iterator])
            reply = Response(body, status_code=response.status_code, headers=dict(response.headers))
            with lock:
                if stamp in receipts:
                    receipts[stamp] = (digest, reply)
            return reply
        finally:
            request_session.reset(token)
