"""Review is read-only. A separate optional route accepts an opaque confirmation."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from api.directive_models import CheckInput, ConfirmInput, DiscardInput, PollInput, PreviewInput
from api.directives import PreviewBook
from api.providers import LiveProviders
from core.player_control import request_session
from planning.decision_context import ContextError


def install_directives(app: FastAPI, p: LiveProviders, model: Any) -> None:
    book = PreviewBook(p, model)

    @app.post("/api/directives/check")
    def check(payload: CheckInput, request: Request) -> Any:
        ref = PreviewInput(message="仅核对当前预览", **payload.model_dump())
        try:
            return book.preview(request_session.get() or "", request.headers.get("x-sc2-request", ""), ref, check=True)
        except ContextError as exc:
            return JSONResponse(
                {"ok": False, "error": str(exc), "memory_write": False, "can_dispatch": False}, status_code=409
            )

    @app.post("/api/directives/poll")
    def poll(payload: PollInput) -> Any:
        try:
            return book.poll(request_session.get() or "", payload)
        except ContextError as exc:
            return JSONResponse(dict(ok=False, error=str(exc), can_dispatch=False, memory_write=False), status_code=409)

    @app.post("/api/directives/discard")
    def discard(payload: DiscardInput) -> Any:
        try:
            return book.discard(request_session.get() or "", payload.turn)
        except ContextError as exc:
            return JSONResponse(dict(ok=False, error=str(exc), can_dispatch=False, memory_write=False), status_code=409)

    @app.post("/api/directives/route")
    @app.post("/api/directives/preview")
    @app.post("/api/directives/revise")
    def preview(payload: PreviewInput, request: Request) -> Any:
        try:
            return book.preview(
                request_session.get() or "",
                request.headers.get("x-sc2-request", ""),
                payload,
                revision=request.url.path.endswith("/revise"),
                async_mode=request.url.path.endswith("/route"),
            )
        except ContextError as exc:
            return JSONResponse(
                {"ok": False, "error": str(exc), "memory_write": False, "can_dispatch": False}, status_code=409
            )

    if p.directive_commit_handler is None:
        return

    @app.post("/api/directives/confirm")
    def confirm(payload: ConfirmInput, request: Request) -> Any:
        sid = request_session.get()
        if not sid or not request.headers.get("x-sc2-request", "").strip():
            return JSONResponse({"ok": False, "error": "缺少本局标识或确认请求编号。"}, status_code=409)
        try:
            draft = book.take_review(sid, payload)
        except ContextError as exc:
            return JSONResponse({"ok": False, "error": str(exc), "orders_submitted": False}, status_code=409)
        # Do not hold the preview lock across the child-process handoff.
        handler = p.directive_commit_handler
        if handler is None:
            return JSONResponse({"ok": False, "error": "本局确认已关闭。", "orders_submitted": False}, status_code=409)
        result = handler({"draft": draft})
        return JSONResponse(result, status_code=200 if result.get("ok") else 409)
