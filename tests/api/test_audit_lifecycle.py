"""Session endpoints must be restartable after natural finish and startup failure."""

from api.app import GameStartRequest, create_app
from api.game_lifecycle import start_game, sync_session
from api.live_payload import state_payload
from api.providers import LiveProviders
from core.game_service import LiveGameService
from runtime.session import GameSessionController


class Service:
    def __init__(self):
        self.running = False
        self.error = None

    def status(self):
        return {"running": self.running, "error": self.error}

    def start_game(self, **kwargs):
        self.running = True
        return True


def test_start_endpoint_can_start_again_without_manual_stop():
    service = Service()
    app = create_app(LiveProviders(live_game_service=service))
    start = next(route.endpoint for route in app.routes if getattr(route, "path", None) == "/api/game/start")
    assert start(GameStartRequest())["ok"]
    assert not start(GameStartRequest())["ok"], "a genuinely running game must still reject a duplicate start"
    service.running = False
    assert start(GameStartRequest())["ok"]


def test_crash_clears_old_request_identity_and_requires_explicit_restart():
    service, controller = Service(), GameSessionController()
    request = GameStartRequest()
    assert start_game(controller, service, request)["ok"]
    service.running, service.error = False, "synthetic crash"
    sync_session(controller, service)
    assert controller.status == "crashed" and not service.running
    assert start_game(controller, service, request)["ok"]


def test_start_now_is_reflected_in_status_and_inflight_start_is_not_reset():
    service, controller = Service(), GameSessionController()
    service.running = True
    sync_session(controller, service)
    assert controller.status == "running"
    controller = GameSessionController()
    controller.start("pending")
    service.running = False
    sync_session(controller, service)
    assert controller.status == "starting"


def test_synchronous_spawn_failure_can_be_retried():
    class Broken(Service):
        def start_game(self, **kwargs):
            raise OSError("spawn unavailable")

    controller = GameSessionController()
    assert not start_game(controller, Broken(), GameStartRequest())["ok"]
    assert start_game(controller, Service(), GameStartRequest())["ok"]


def test_error_before_first_state_is_not_demo_and_result_survives_finish():
    service = LiveGameService()
    service._apply_update({"kind": "finished", "payload": {"error": "synthetic startup error", "result": None}})
    payload = state_payload(LiveProviders(live_game_service=service))
    assert payload["source"] == "error" and payload["error"] == "synthetic startup error"
    service._apply_update({"kind": "finished", "payload": {"result": "Victory"}})
    assert service.result_payload() == "Victory"
