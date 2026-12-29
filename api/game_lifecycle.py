"""Keep the HTTP session view aligned with the resident game's actual lifetime."""

from typing import Any

from runtime.session import GameSessionController


def sync_session(controller: GameSessionController, service: Any) -> None:
    if service is None:
        return
    status = service.status()
    if status.get("running"):
        if controller.status not in {"starting", "running"}:
            controller.start()
            controller.mark_running()
        if status.get("session_id"):
            controller.session_id = status["session_id"]
    elif controller.status == "running":
        if status.get("error"):
            controller.mark_crashed()
        else:
            controller.stop()


def start_game(controller: GameSessionController, service: Any, request: Any) -> dict[str, Any]:
    if service is None:
        return {"ok": False, "error": "常驻服务未启用（用 --service 启动，见 ADR-0034）"}
    sync_session(controller, service)
    session = controller.start(request_id=request.map_name + str(request.game_seconds))
    if session.get("duplicate"):
        return {"ok": False, "running": service.running, "session": controller.status}
    overrides = {key: value for key, value in (("race", request.race), ("strategy_ref", request.strategy_ref)) if value}
    try:
        started = service.start_game(map_name=request.map_name, game_seconds=request.game_seconds, **overrides)
    except Exception as exc:
        controller.mark_crashed()
        return {"ok": False, "running": service.running, "session": controller.status, "error": str(exc)}
    if started:
        controller.session_id = getattr(service, "session_id", None) or controller.session_id
        controller.mark_running()
    else:
        controller.stop()
    return {"ok": started, "running": service.running, "session": controller.status}
