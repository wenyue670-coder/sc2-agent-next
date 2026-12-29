"""Local-cockpit request guard (006 P0-4) and response hardening (006 P0-5).

The cockpit is served from this process on loopback, so a page on another origin has no
business posting to it. Without a guard a bodyless POST is a "simple request": the browser
sends it without a preflight, and any tab can stop the game or trigger a retreat.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# Every script tag in the cockpit is an external module, so script-src stays strict; the
# markup uses style attributes throughout, so style-src cannot.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
)


class EmptyRequest(BaseModel):
    """A state change with no arguments still sends a JSON body, so the browser preflights
    it instead of treating it as a cross-site simple request (006 P0-4)."""


def host_only(value: str | None) -> str:
    """Host header without its port (and without the brackets of an IPv6 literal)."""
    if not value:
        return ""
    host = value.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def same_loopback_origin(origin: str, host_header: str | None) -> bool:
    """True when Origin points at the same loopback host this request was addressed to."""
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    origin_host = (parsed.hostname or "").lower()
    return origin_host in LOOPBACK_HOSTS and origin_host == host_only(host_header)


def _rejection(request: Request) -> JSONResponse | None:
    """The 403 for a state change that did not come from the cockpit, else None."""
    if request.method not in STATE_CHANGING_METHODS or not request.url.path.startswith("/api/"):
        return None
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        return JSONResponse({"ok": False, "error": "state changes require a JSON body"}, status_code=403)
    origin = request.headers.get("origin")
    if origin is not None:
        if not same_loopback_origin(origin, request.headers.get("host")):
            return JSONResponse({"ok": False, "error": "cross-origin request rejected"}, status_code=403)
    elif host_only(request.headers.get("host")) not in LOOPBACK_HOSTS:
        return JSONResponse({"ok": False, "error": "unknown host rejected"}, status_code=403)
    return None


def install_security_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def guard(request: Request, call_next: Callable[[Request], Any]) -> Any:
        rejection = _rejection(request)
        if rejection is not None:
            return rejection
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response
