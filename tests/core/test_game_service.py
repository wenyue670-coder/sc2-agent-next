"""Resident service mode tests (ADR-0034).

Three layers, none of which needs StarCraft II:

1. the command dispatch table, against a real LivePipeline with a fake port;
2. the parent-side update handling and the request/response (including timeout);
3. a real spawned child process with an injected fake port, so queue transport, pickling,
   the reader thread and the command round trip are exercised for real.
"""

from __future__ import annotations

import multiprocessing
import threading
import time
from typing import Any, cast

import pytest

from core.game_service import (
    COMMAND_KINDS,
    LiveGameService,
    _handle_command,
    run_game_child,
)
from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2, RawGameState
from game.events import ApplyResult
from game.state import PlayerState, UnitInstance

MAIN_START = (30.0, 30.0)
ENEMY_START = (170.0, 170.0)


def _require_process_queues() -> None:
    """Skip when the environment forbids multiprocessing queues.

    On Windows a multiprocessing.Queue is a named pipe; a restricted sandbox denies
    CreateFile on it with WinError 5. That is an environment limit, not a defect, so the
    test declares the dependency instead of pretending to cover the code.
    """
    try:
        queue = multiprocessing.get_context("spawn").Queue()
    except (PermissionError, OSError) as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"multiprocessing queues unavailable in this environment: {exc}")
    else:
        queue.close()


class StubQueue:
    """Records what the parent would send, without needing a real pipe."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def put(self, item: dict[str, Any]) -> None:
        self.sent.append(item)


class AliveProcess:
    def is_alive(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# shared fakes (module level so multiprocessing spawn can pickle them by reference)
# ---------------------------------------------------------------------------


def _geometry() -> dict[str, Any]:
    return {
        "map_size": {"width": 200, "height": 200},
        "playable_area": {"tl": {"x": 8, "y": 8}, "br": {"x": 192, "y": 192}},
        "pathing": [[1] * 25 for _ in range(25)],
        "pathing_step": 8,
        "height": [[100.0] * 25 for _ in range(25)],
        "height_step": 8,
        "player_start_location": {"x": MAIN_START[0], "y": MAIN_START[1]},
        "start_locations": [{"x": ENEMY_START[0], "y": ENEMY_START[1]}],
        "mineral_fields": [{"x": 44.0, "y": 44.0}],
        "vespene_geysers": [{"x": 46.0, "y": 46.0}],
    }


def _raw(seq: int) -> RawGameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"scv{i}",
            type_ref="terran/scv",
            owner=0,
            pos=Point2(MAIN_START[0] + i, MAIN_START[1]),
            hp=45,
            hp_max=45,
        )
        for i in range(3)
    )
    return RawGameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=3, supply_cap=15)},
        units=units,
        buildings=(),
        map_layers={},
    )


class FakePort:
    """Feeds a fixed number of frames instead of launching SC2."""

    def __init__(self, sink, frames: int = 6, delay: float = 0.05) -> None:
        self.map_geometry = _geometry()
        self.last_apply_errors: list[dict[str, Any]] = []
        # RealSc2GamePort gained this when run_game's return value stopped being discarded.
        self.last_result: str | None = None
        self.submitted: list[Any] = []
        self._sink = sink
        self._frames = frames
        self._delay = delay

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        self.submitted.extend(intents)
        return [ApplyResult(intent_id=i.intent_id or "", ok=True) for i in intents]

    def start(self) -> None:
        for seq in range(1, self._frames + 1):
            self._sink(_raw(seq))
            time.sleep(self._delay)


def fake_port_factory(config: Any, sink) -> Any:
    """Module-level so it survives spawn pickling."""
    return FakePort(sink, frames=40, delay=0.05)


def _pipeline() -> LivePipeline:
    pipeline = LivePipeline(
        config=LivePipelineConfig(race="terran", strategy_ref="worker_rush", group_type_ref="terran/scv")
    )
    pipeline.port = cast(Any, FakePort(lambda raw: None))
    pipeline.on_raw_state(_raw(1))
    return pipeline


# ---------------------------------------------------------------------------
# 1. command dispatch
# ---------------------------------------------------------------------------


def test_every_declared_command_kind_is_dispatchable() -> None:
    pipeline = _pipeline()
    for kind in COMMAND_KINDS:
        result = _handle_command(pipeline, kind, {})
        assert isinstance(result, dict), kind
        assert "unknown command kind" not in str(result.get("error", "")), kind


def test_unknown_command_kind_is_reported() -> None:
    result = _handle_command(_pipeline(), "self_destruct", {})
    assert result["ok"] is False
    assert "unknown command kind" in result["error"]


def test_runtime_command_reaches_the_pipeline() -> None:
    pipeline = _pipeline()
    result = _handle_command(pipeline, "runtime_command", {"op": "refill_group"})
    assert "ok" in result
    unknown = _handle_command(pipeline, "runtime_command", {"op": "nonsense"})
    assert unknown["ok"] is False


def test_direct_command_converts_the_target_point() -> None:
    pipeline = _pipeline()
    result = _handle_command(
        pipeline,
        "direct_command",
        {"unit_refs": ["scv0"], "action": "move", "target": {"x": 42.0, "y": 24.0}},
    )
    assert result["ok"] is True
    port = cast(FakePort, pipeline.port)
    assert port.submitted[-1].target == Point2(42.0, 24.0)


def test_macro_commands_round_trip() -> None:
    pipeline = _pipeline()
    assert _handle_command(pipeline, "macro_enabled", {"enabled": True})["enabled"] is True
    assert _handle_command(pipeline, "macro_status", {})["enabled"] is True


def test_apply_strategy_rejects_a_bad_spec_instead_of_raising() -> None:
    result = _handle_command(_pipeline(), "apply_strategy", {"strategy": {"nope": 1}})
    assert result["ok"] is False
    assert "error" in result


# ---------------------------------------------------------------------------
# 2. parent-side update handling and request/response
# ---------------------------------------------------------------------------


def test_updates_populate_the_provider_snapshots() -> None:
    service = LiveGameService()
    service._apply_update({"kind": "state", "payload": {"seq": 7, "flow": {"strategies": [1], "groups": []}}})
    service._apply_update({"kind": "layers", "payload": {"creep": {"width": 2}}})
    service._apply_update({"kind": "history", "payload": {"minerals": [[1.0, 50]]}})
    service._apply_update({"kind": "projection", "payload": {"minerals": [[0, 50]]}})
    service._apply_update({"kind": "geometry", "payload": _geometry()})
    service._apply_update({"kind": "apply_errors", "payload": [{"reason": "no unit"}]})

    state = service.state_payload()
    assert state is not None and state["seq"] == 7
    assert state["map_layers"] == {"creep": {"width": 2}}, "layers are merged back into the state payload"
    assert service.flow_payload()["strategies"] == [1]
    assert service.history_payload() == {"minerals": [[1.0, 50]]}
    assert service.projection_payload() == {"minerals": [[0, 50]]}
    assert service.map_geometry() is not None
    assert service.apply_errors() == [{"reason": "no unit"}]
    assert service.status()["frames"] == 1


def test_finished_message_ends_the_stream_and_keeps_the_error() -> None:
    service = LiveGameService()
    assert service._apply_update({"kind": "finished", "payload": {"error": "boom"}}) is True
    status = service.status()
    assert status["finished"] is True
    assert status["error"] == "boom"


def test_call_without_a_running_game_is_an_explicit_failure() -> None:
    service = LiveGameService()
    result = service.call("runtime_command", {"op": "refill_group"})
    assert result["ok"] is False
    assert "没有正在运行的对局" in result["error"]


def test_call_rejects_unknown_kinds_before_sending() -> None:
    service = LiveGameService()
    assert service.call("rm_rf")["ok"] is False


def test_call_times_out_without_claiming_success() -> None:
    """A blind {"ok": true, "queued": true} is exactly what this must never return."""
    service = LiveGameService(command_timeout=0.2)
    sent = StubQueue()
    service._commands = sent
    service._process = AliveProcess()
    result = service.call("macro_status")
    assert result["ok"] is False
    assert "超时" in result["error"]
    assert sent.sent and sent.sent[0]["kind"] == "macro_status", "the command was still sent"


def test_result_messages_unblock_the_waiting_caller() -> None:
    service = LiveGameService(command_timeout=2.0)
    service._commands = StubQueue()
    service._process = AliveProcess()

    def answer() -> None:
        time.sleep(0.1)
        service._apply_update({"kind": "result", "id": 1, "payload": {"ok": True, "enabled": True}})

    threading.Thread(target=answer, daemon=True).start()
    result = service.call("macro_status")
    assert result == {"ok": True, "enabled": True}


def test_a_send_failure_is_reported_not_swallowed() -> None:
    class BrokenQueue:
        def put(self, item: dict[str, Any]) -> None:
            raise OSError("pipe is gone")

    service = LiveGameService(command_timeout=0.2)
    service._commands = BrokenQueue()
    service._process = AliveProcess()
    result = service.call("macro_status")
    assert result["ok"] is False
    assert "联系不上游戏进程" in result["error"]


# ---------------------------------------------------------------------------
# 3. real child process (no SC2: the port factory is injected)
# ---------------------------------------------------------------------------


def test_child_process_streams_snapshots_and_answers_commands() -> None:
    _require_process_queues()
    service = LiveGameService(
        command_timeout=10.0,
        base_config={"race": "terran", "strategy_ref": "worker_rush", "group_type_ref": "terran/scv"},
        port_factory=fake_port_factory,
    )
    assert service.start_game(map_name="fixture", game_seconds=None) is True
    try:
        deadline = time.time() + 30
        while time.time() < deadline and service.state_payload() is None:
            time.sleep(0.1)
        state = service.state_payload()
        assert state is not None, "no state crossed the process boundary"
        assert state["units"], "the child ran the full pipeline, so units must be present"
        assert "flow" in state, "flow comes from the pipeline, not from a bare port"

        # A second start must be refused while this child lives (ADR-0010).
        assert service.start_game(map_name="fixture") is False

        answer = service.call("macro_status")
        assert answer.get("enabled") is False, answer

        toggled = service.call("macro_enabled", {"enabled": True})
        assert toggled.get("enabled") is True, toggled

        while time.time() < deadline and service.map_geometry() is None:
            time.sleep(0.1)
        assert service.map_geometry() is not None, "captured geometry never arrived"
        assert service.status()["frames"] > 0
    finally:
        service.stop_game()
    assert service.running is False, "stop_game must really end the child process"

    # A new game with the same request parameters must be startable again (service mode is
    # meant to run game after game); a zombie Process object must not block it.
    assert service.start_game(map_name="fixture") is True
    try:
        deadline = time.time() + 30
        while time.time() < deadline and service.state_payload() is None:
            time.sleep(0.1)
        assert service.state_payload() is not None, "the second game never streamed a frame"
    finally:
        service.stop_game()


def test_child_reports_a_port_failure_instead_of_hanging() -> None:
    _require_process_queues()
    service = LiveGameService(base_config={"race": "terran"}, port_factory=broken_port_factory)
    assert service.start_game(map_name="fixture") is True
    deadline = time.time() + 30
    while time.time() < deadline and not service.status()["finished"]:
        time.sleep(0.1)
    status = service.status()
    assert status["finished"] is True
    assert status["error"] and "BrokenPort" in status["error"]
    service.stop_game()


class BrokenPort:
    """Port whose start() blows up, to prove failures surface as status, not as a hang."""

    def __init__(self) -> None:
        self.map_geometry = None
        self.last_apply_errors: list[dict[str, Any]] = []
        self.last_result: str | None = None

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        return []

    def start(self) -> None:
        raise RuntimeError("BrokenPort cannot start")


def broken_port_factory(config: Any, sink) -> Any:
    return BrokenPort()


def test_child_entry_is_importable_by_name() -> None:
    """multiprocessing spawn re-imports the target, so it must be module level."""
    assert run_game_child.__module__ == "core.game_service"
    assert fake_port_factory.__module__ == __name__


def test_previous_reader_cannot_close_or_replace_a_new_game():
    service = LiveGameService()
    service.session_id = "new"
    service._apply_update({"kind": "state", "payload": {"seq": 5, "running": True}}, "new")
    for kind in ["finished", "state", "layers", "apply_errors", "result"]:
        assert service._apply_update({"kind": kind, "payload": {"seq": 99}}, "old")
    assert service.state_payload()["seq"] == 5
    assert service.state_payload()["running"] and not service.status()["finished"]


def test_error_count_continues_beyond_the_driver_window():
    from api.live_payload import health_payload
    from api.providers import LiveProviders

    service = LiveGameService()
    providers = LiveProviders(apply_errors_provider=service.apply_errors)
    for last in [200, 201]:
        errors = [{"error_seq": i, "reason": "same"} for i in range(last - 199, last + 1)]
        service._apply_update({"kind": "apply_errors", "payload": errors})
        health = health_payload(providers)
        assert health["apply_error_count"] == last
        assert health["apply_errors"][-1]["error_seq"] == last
