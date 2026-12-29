"""One preview per session, generated off the game thread. Apply only by opaque receipt."""

from threading import Lock
from time import monotonic
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from api.live_payload import state_payload
from api.providers import LiveProviders
from core.player_control import failure, request_session
from planning.command import DURATION, MAX_AGE, basis, evidence, parse, prompt, valid


class Receipt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ticket: str = Field(min_length=1, max_length=40)


def install_posture(app: FastAPI, p: LiveProviders, client: Any) -> None:
    lock = Lock()
    busy = Lock()
    pending: dict[str, Any] = {}
    recent: dict[str, Any] = {}

    @app.post("/api/posture/preview")
    def preview() -> dict[str, Any]:
        state = state_payload(p)
        sid = request_session.get()
        board = state.get("command_board") or {}
        if not sid or state.get("session_id") != sid or not board.get("choices"):
            return failure("当前没有可用的步兵战术调整。")
        if client is None or p.runtime_command_handler is None:
            return failure("需要连接模型和实时对局。")
        if not busy.acquire(blocking=False):
            return failure("上一次判断还在进行。")
        try:
            with lock:
                pending.clear()
            start = monotonic()
            # The clock alone cannot justify a second, contradictory order.
            # A new receipt never renews the lifetime of the original sample.
            key = prompt({**state, "game_time": 0})
            cached = (
                recent.get("key") == key
                and start - recent["completed"] < 12
                and start - recent["start"] < MAX_AGE
                and valid(state, recent["draft"])
            )
            if cached:
                start, draft = recent["start"], recent["draft"]
                action, signal = draft["choice"], draft["evidence"]
            else:
                recent.clear()
                try:
                    answer = client.complete(prompt(state))
                except Exception:
                    return failure("模型暂不可用，沿用本地策略。")
                choice = parse(answer, state)
                if choice is None:
                    return failure("模型未给出有效选项及依据，沿用本地策略。")
                action, signal = choice
                draft = dict(
                    session_id=sid,
                    revision=state["control_revision"],
                    at=state["game_time"],
                    basis=basis(board),
                    choice=action,
                    evidence=signal,
                )
                if monotonic() - start > MAX_AGE or not valid(state_payload(p), draft):
                    return {**failure("战况已变化或回复过期，请重新判断。"), "status": "stale", "choice": action}
                recent.update(key=key, start=start, completed=monotonic(), draft=draft)
            keep = action == "KEEP"
            label = "维持本地节奏" if keep else board["choices"][action]
            result = dict(
                ok=True,
                cached=cached,
                status="keep" if keep else "preview",
                choice=action,
                evidence=signal,
                reply=f"依据采样时的情况，{evidence(state)[signal]}。{label}。",
                at=draft["at"],
            )
            if not keep:
                ticket = uuid4().hex
                result.update(ticket=ticket, duration=DURATION[action])
                with lock:
                    pending.update(draft=draft, ticket=ticket, start=start)
            return result
        finally:
            busy.release()

    @app.post("/api/posture/apply")
    def apply(receipt: Receipt) -> dict[str, Any]:
        sid = request_session.get()
        with lock:
            if not sid or pending.get("ticket") != receipt.ticket or pending["draft"]["session_id"] != sid:
                return failure("调整凭据已使用或无效。")
            draft, start = pending["draft"], pending["start"]
            pending.clear()
        if not p.runtime_command_handler or monotonic() - start > MAX_AGE or not valid(state_payload(p), draft):
            return failure("方案过期或战况变化，未调整。")
        return p.runtime_command_handler({**draft, "op": "posture"})

    @app.post("/api/posture/cancel")
    def cancel(receipt: Receipt) -> dict[str, Any]:
        if not p.runtime_command_handler or not request_session.get():
            return failure("对局已结束。")
        return p.runtime_command_handler(dict(op="posture", session_id=request_session.get(), cancel=receipt.ticket))
