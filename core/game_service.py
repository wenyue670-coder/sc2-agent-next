"""Resident HTTP service and per-game pipeline. See ADR-0034."""

from __future__ import annotations

import contextlib
import logging
import multiprocessing
import os
import queue as queue_mod
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from core.player_control import request_session
from core.service_commands import handle_command

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_COMMAND_TIMEOUT",
    "COMMAND_KINDS",
    "LiveGameService",
    "real_port_factory",
    "run_game_child",
]

DEFAULT_COMMAND_TIMEOUT = 5.0
DEFAULT_LAYER_INTERVAL = 2.0
DEFAULT_HISTORY_INTERVAL = 1.0

COMMAND_KINDS = (
    "runtime_command",
    "directive_commit",
    "direct_command",
    "macro_enabled",
    "macro_status",
    "apply_strategy",
    "register_strategy",
    "list_custom_strategies",
    "flow_patch",
)


def real_port_factory(config: Any, sink: Callable[[Any], Any]) -> Any:
    """Default port factory for the child process (importable, therefore picklable)."""
    from driver import RealSc2GamePort

    return RealSc2GamePort(
        map_name=config.map_name,
        sink=sink,
        game_time_limit=config.game_seconds,
        race=config.race,
        opponent_race=config.opponent_race,
        difficulty=config.difficulty,
        realtime=False,
    )


_handle_command = handle_command


def run_game_child(
    config_data: dict[str, Any],
    updates: Any,
    commands: Any,
    sc2_path: str | None = None,
    port_factory: Callable[[Any, Callable[[Any], Any]], Any] = real_port_factory,
    layer_interval: float = DEFAULT_LAYER_INTERVAL,
    history_interval: float = DEFAULT_HISTORY_INTERVAL,
) -> None:
    """Child entry point: run one game with a full pipeline, talk over two queues."""
    if sc2_path:
        os.environ["SC2PATH"] = sc2_path
    from core.live_pipeline import LivePipeline, LivePipelineConfig

    config_data = dict(config_data)
    sid = config_data.pop("_session_id", None)
    config = LivePipelineConfig(**config_data)
    pipeline = LivePipeline(config=config)
    if sid:
        pipeline.control.session_id = sid

    sent_geometry = False
    last_layers_at = -1e9
    last_history_at = -1e9
    last_projection: Any = None
    previous_errors: list[dict[str, Any]] = []

    pending_reviews: list[dict[str, Any]] = []

    def reply(message: dict[str, Any]) -> None:
        command_id = message.get("id")
        kind = str(message.get("kind", ""))
        try:
            if sid and message.get("session_id") != sid:
                result = {"ok": False, "error": "该命令所属的对局已结束。"}
            else:
                result = _handle_command(pipeline, kind, dict(message.get("payload") or {}))
        except Exception as exc:  # a bad command must not kill the game
            logger.exception("command %s failed: %s", kind, exc)
            result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        updates.put({"kind": "result", "id": command_id, "payload": result})

    def drain_commands() -> None:
        for _ in range(64):
            try:
                message = commands.get_nowait()
            except (queue_mod.Empty, OSError, EOFError):  # queue empty or closed during shutdown
                return
            if message is None:
                return
            if message.get("kind") == "directive_commit":
                pending_reviews.append(message)
            else:
                reply(message)

    def sink(raw: Any) -> None:
        nonlocal sent_geometry, last_layers_at, last_history_at, last_projection, previous_errors
        payload = pipeline.on_raw_state(raw)
        # A review needs this frame's final roster and ledger. All other commands keep their original timing.
        if pending_reviews:
            for message in pending_reviews:
                reply(message)
            pending_reviews.clear()
            payload = pipeline.state_provider() or payload

        now = float(raw.game_time)
        # State every frame, but without the heavy map layer grids (ADR-0034).
        light = {key: value for key, value in payload.items() if key != "map_layers"}
        light["map_layer_ids"] = sorted((payload.get("map_layers") or {}).keys())
        updates.put({"kind": "state", "payload": light})

        if now - last_layers_at >= layer_interval:
            last_layers_at = now
            updates.put({"kind": "layers", "payload": payload.get("map_layers") or {}})

        if now - last_history_at >= history_interval:
            last_history_at = now
            updates.put({"kind": "history", "payload": pipeline.history_provider()})

        projection = pipeline.projection_provider()
        if projection is not None and projection is not last_projection:
            last_projection = projection
            updates.put({"kind": "projection", "payload": projection})

        if not sent_geometry:
            geometry = pipeline.map_geometry_provider()
            if geometry:
                sent_geometry = True
                updates.put({"kind": "geometry", "payload": geometry})

        errors = pipeline.apply_errors_provider()
        if errors != previous_errors:
            previous_errors = errors
            updates.put({"kind": "apply_errors", "payload": errors})

    pipeline.before_actions = drain_commands
    port = port_factory(config, sink)
    pipeline.port = port
    error: str | None = None
    try:
        port.start()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        logger.exception("game process failed: %s", exc)
    finally:
        updates.put({"kind": "finished", "payload": {"error": error, "result": getattr(port, "last_result", None)}})


@dataclass
class LiveGameService:
    """Parent-side handle on the game child process."""

    sc2_path: str | None = None
    command_timeout: float = DEFAULT_COMMAND_TIMEOUT
    base_config: dict[str, Any] = field(default_factory=dict)
    port_factory: Callable[[Any, Callable[[Any], Any]], Any] = real_port_factory

    def __post_init__(self) -> None:
        self._lock = threading.Lock()
        self.session_id: str | None = None
        self._state: dict[str, Any] | None = None
        self._layers: dict[str, Any] = {}
        self._history: dict[str, Any] | None = None
        self._projection: dict[str, Any] | None = None
        self._geometry: dict[str, Any] | None = None
        self._apply_errors: list[dict[str, Any]] = []
        self._last_error: str | None = None
        self._last_result: str | None = None
        self._finished = False
        self._frames = 0
        self._results: dict[int, dict[str, Any]] = {}
        self._events: dict[int, threading.Event] = {}
        self._next_id = 1
        self._updates: Any = None
        self._commands: Any = None
        self._process: Any = None
        self._reader: threading.Thread | None = None

    # ---- lifecycle -------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def start_game(self, map_name: str = "auto", game_seconds: int | None = None, **overrides: Any) -> bool:
        """Start one game. Refuses while another child is alive (ADR-0010)."""
        if self._process is not None:
            # A finished child can leave a zombie Process object (is_alive() stays True until
            # join() is called), which would otherwise block every future start.
            if self._process.is_alive():
                return False
            self._process.join(timeout=0)
            self._process.close()
            self._process = None
        config_data = dict(self.base_config)
        config_data["map_name"] = map_name
        config_data["game_seconds"] = game_seconds
        config_data.update(overrides)

        context = multiprocessing.get_context("spawn")
        sid = uuid4().hex
        config_data["_session_id"] = sid
        updates, commands = context.Queue(), context.Queue()
        with self._lock:
            self.session_id = sid
            self._updates, self._commands = updates, commands
            self._state = None
            self._layers = {}
            self._history = None
            self._projection = None
            self._geometry = None
            self._apply_errors = []
            self._last_error = None
            self._last_result = None
            self._finished = False
            self._frames = 0
        self._process = context.Process(
            target=run_game_child,
            args=(config_data, self._updates, self._commands, self.sc2_path, self.port_factory),
            daemon=True,
            name="sc2-game-child",
        )
        self._process.start()
        self._reader = threading.Thread(
            target=self._read_loop, args=(updates, sid), daemon=True, name="sc2-service-reader"
        )
        self._reader.start()
        logger.info("service mode: game child started (map=%s, seconds=%s)", map_name, game_seconds)
        return True

    def stop_game(self) -> bool:
        """Terminate the child: this is what gives 'stop' real semantics (ADR-0034)."""
        process = self._process
        if process is None or not process.is_alive():
            return False
        process.terminate()
        process.join(timeout=10)
        if process.is_alive():
            # terminate() is only a request; a child stuck inside SC2 must not outlive us
            # and keep the next start_game blocked (006 P1-6).
            process.kill()
            process.join(timeout=10)
        self._reap_process()
        self._apply_update({"kind": "finished", "payload": {}}, self.session_id)
        logger.info("service mode: game child terminated")
        return True

    def _reap_process(self) -> None:
        """Join and close the child handle so repeated start/stop leaves no zombies."""
        process = self._process
        if process is None:
            return
        process.join(timeout=0)
        with contextlib.suppress(ValueError):
            process.close()
        self._process = None

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "service": True,
                "session_id": self.session_id,
                "frames": self._frames,
                "has_state": self._state is not None,
                "finished": self._finished,
                "error": self._last_error,
            }

    # ---- providers -------------------------------------------------------

    def state_payload(self) -> dict[str, Any] | None:
        with self._lock:
            if self._state is None:
                if self._last_error:
                    return {
                        "source": "error",
                        "running": False,
                        "error": self._last_error,
                        "result": self._last_result,
                        "seq": 0,
                        "game_time": 0,
                        "players": {},
                        "units": [],
                        "buildings": [],
                        "map_layers": {},
                    }
                return None
            payload = dict(self._state)
            payload["map_layers"] = self._layers
            return payload

    def flow_payload(self) -> dict[str, Any]:
        with self._lock:
            if self._state is None:
                return {"strategies": [], "groups": []}
            return dict(self._state.get("flow") or {"strategies": [], "groups": []})

    def history_payload(self) -> dict[str, Any] | None:
        with self._lock:
            return self._history

    def projection_payload(self) -> dict[str, Any] | None:
        with self._lock:
            return self._projection

    def map_geometry(self) -> dict[str, Any] | None:
        with self._lock:
            return self._geometry

    def apply_errors(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._apply_errors)

    def result_payload(self) -> str | None:
        with self._lock:
            return self._last_result

    # ---- commands --------------------------------------------------------

    def call(self, kind: str, payload: dict[str, Any] | None = None, timeout: float | None = None) -> dict[str, Any]:
        """Send a command and wait for the child's answer (never a blind ok)."""
        if kind not in COMMAND_KINDS:
            return {"ok": False, "error": f"unknown command kind {kind!r}"}
        if not self.running or self._commands is None:
            return {"ok": False, "error": "当前没有正在运行的对局"}
        with self._lock:
            target = self._commands
            sid = self.session_id
            expected = request_session.get()
            if expected is not None and expected != sid:
                return {"ok": False, "error": "对局已变化，请刷新。"}
            command_id = self._next_id
            self._next_id += 1
            done = threading.Event()
            self._events[command_id] = done
        try:
            target.put({"id": command_id, "kind": kind, "session_id": sid, "payload": dict(payload or {})})
        except Exception as exc:
            with self._lock:
                self._events.pop(command_id, None)
            return {"ok": False, "error": f"联系不上游戏进程：{exc}"}
        if not done.wait(self.command_timeout if timeout is None else timeout):
            with self._lock:
                self._events.pop(command_id, None)
            return {
                "ok": False,
                "status": "unknown",
                "error": "等游戏进程回应超时；这条指令可能已经生效了",
            }
        with self._lock:
            self._events.pop(command_id, None)
            return self._results.pop(command_id, {"ok": False, "error": "指令没有等到结果（进程可能已退出）"})

    # ---- reader ----------------------------------------------------------

    def _read_loop(self, updates: Any, sid: str) -> None:
        while True:
            try:
                message = updates.get(timeout=1.0)
            except queue_mod.Empty:
                if sid != self.session_id or not self.running:
                    break
                continue
            except (OSError, EOFError):
                break
            if message is None:
                break
            if self._apply_update(message, sid):
                break

    def _apply_update(self, message: dict[str, Any], sid: str | None = None) -> bool:
        """Apply one child message; returns True when the stream is finished."""
        kind = str(message.get("kind", ""))
        payload = message.get("payload")
        if kind == "result":
            command_id = message.get("id")
            with self._lock:
                if sid and sid != self.session_id:
                    return True
                if isinstance(command_id, int) and command_id in self._events:
                    self._results[command_id] = dict(payload or {})
                    event = self._events.get(command_id)
                else:
                    event = None
            if event is not None:
                event.set()
            return False
        with self._lock:
            if sid and sid != self.session_id:
                return True
            if kind == "state":
                self._state = dict(payload or {})
                self._frames += 1
            elif kind == "layers":
                self._layers = dict(payload or {})
            elif kind == "history":
                self._history = dict(payload or {})
            elif kind == "projection":
                self._projection = dict(payload or {})
            elif kind == "geometry":
                self._geometry = dict(payload or {})
            elif kind == "apply_errors":
                self._apply_errors = list(payload or [])
            elif kind == "finished":
                self._finished = True
                self._last_error = (payload or {}).get("error")
                self._last_result = (payload or {}).get("result")
                if self._state is not None:
                    self._state = {**self._state, "running": False, "result": (payload or {}).get("result")}
                return True
        return False
