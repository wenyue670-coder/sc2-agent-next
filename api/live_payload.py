"""Read-only payload assembly shared by /api/live and its individual endpoints (Q5).

The cockpit used to poll six endpoints every second.  The merged endpoint must return the
same dictionaries the individual routes return - so the logic lives here once and both
surfaces call it.  This module is pure: it reads providers/AppDeps and returns dicts.
"""

from __future__ import annotations

from typing import Any

from api.providers import LiveProviders


def state_payload(p: LiveProviders) -> dict[str, Any]:
    if p.live_game_service is not None:
        live = p.live_game_service.state_payload()
        if live is not None:
            return live
    if p.live_state_provider is not None:
        live = p.live_state_provider()
        if live is not None:
            return live
    # Fake/offline state so the UI is always exercisable.
    return {
        "source": "fake",
        "running": False,
        "seq": 0,
        "game_time": 0.0,
        "tick": 0,
        "players": {
            "0": {
                "player_id": 0,
                "race": "terran",
                "minerals": 500,
                "vespene": 100,
                "supply_used": 12,
                "supply_cap": 20,
            }
        },
        "units": [],
        "buildings": [],
        "map_layers": {},
    }


def projection_payload(deps: Any) -> dict[str, Any]:
    if deps.projection is not None:
        proj = deps.projection
        return {
            "horizon": proj.horizon,
            "start_time": proj.start_time,
            "minerals": proj.curve("minerals"),
            "supply_used": proj.curve("supply_used"),
            # A projection without its warnings hides the parts it knows are wrong (ADR-0036).
            "warnings": proj.warnings(horizon=proj.horizon),
        }
    return {
        "source": "fake",
        "horizon": 60.0,
        "start_time": 0.0,
        "minerals": [(0.0, 500), (30.0, 800), (60.0, 1200)],
        "supply_used": [(0.0, 12), (30.0, 24), (60.0, 40)],
        "warnings": [],
    }


def flow_payload(p: LiveProviders) -> dict[str, Any]:
    if p.live_flow_provider is not None:
        live = p.live_flow_provider()
        if live is not None:
            return live
    return {"strategies": [], "groups": []}


def history_payload(p: LiveProviders) -> dict[str, Any]:
    if p.live_history_provider is not None:
        live = p.live_history_provider()
        if live is not None:
            return live
    return {
        "minerals": [(0.0, 500), (30.0, 800), (60.0, 1200)],
        "vespene": [(0.0, 100), (30.0, 200), (60.0, 350)],
        "supply_used": [(0.0, 12), (30.0, 24), (60.0, 40)],
        "supply_cap": [(0.0, 20), (30.0, 30), (60.0, 40)],
    }


def macro_payload(p: LiveProviders) -> dict[str, Any]:
    if p.macro_status_handler is None:
        return {"enabled": False}
    return p.macro_status_handler()


def health_payload(p: LiveProviders) -> dict[str, Any]:
    """Liveness, plus the tail of commands the game refused to execute."""
    payload: dict[str, Any] = {"status": "ok"}
    if p.apply_errors_provider is not None:
        errors = list(p.apply_errors_provider() or [])
        if errors:
            payload["apply_errors"] = errors[-5:]
            payload["apply_error_count"] = max(len(errors), max(e.get("error_seq", 0) for e in errors))
    if p.result_provider is not None:
        result = p.result_provider()
        if result is not None:
            payload["result"] = result
    return payload


def live_payload(p: LiveProviders, deps: Any) -> dict[str, Any]:
    """Everything the cockpit polls for, in one response (Q5)."""
    live_projection = p.live_projection_provider() if p.live_projection_provider is not None else None
    return {
        "state": state_payload(p),
        "flow": flow_payload(p),
        "projection": live_projection if live_projection is not None else projection_payload(deps),
        "history": history_payload(p),
        "macro": macro_payload(p),
        "health": health_payload(p),
    }
