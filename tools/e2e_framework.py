"""Shared real-machine E2E harness.

Provides a small stateful harness so e2e_* scripts stop duplicating the
port/sink/assert boilerplate. Scripts define ``on_frame`` callbacks and
assertions; the harness owns the game lifecycle.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from core.user_config import load_config
    from driver import probe_environment

    saved = load_config()
    if saved.sc2_path:
        os.environ["SC2PATH"] = saved.sc2_path
    else:
        os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from driver import RealSc2GamePort  # noqa: E402
from game.events import Intent  # noqa: E402

SpawnSpec = tuple[str, int] | tuple[str, int, int] | tuple[str, int, int, str]


class E2EHarness:
    """Stateful real-game E2E harness.

    Subclass or set callbacks. ``on_frame(raw, self)`` is called every frame.
    Add ``(name, predicate)`` assertions; all must pass after the game ends.
    """

    name: str
    game_seconds: int
    race: str
    debug_spawn_units: list[SpawnSpec]
    debug_cheats: list[str]
    frames: int
    port: RealSc2GamePort | None

    def __init__(
        self,
        name: str,
        game_seconds: int = 20,
        race: str = "terran",
        debug_spawn_units: list[SpawnSpec] | None = None,
        debug_cheats: list[str] | None = None,
    ) -> None:
        self.name = name
        self.game_seconds = game_seconds
        self.race = race
        self.debug_spawn_units = debug_spawn_units or []
        self.debug_cheats = debug_cheats or []
        self.frames = 0
        self.port = None
        self._assertions: list[tuple[str, Callable[[E2EHarness], bool]]] = []

    def on_frame(self, raw: Any) -> None:  # override in subclass
        pass

    def add_assertion(self, name: str, predicate: Callable[[E2EHarness], bool]) -> None:
        self._assertions.append((name, predicate))

    def submit(self, intents: list[Intent]) -> None:
        if self.port is None:
            raise RuntimeError("port not started")
        self.port.submit_intents(intents)

    def _sink(self, raw: Any) -> None:
        self.frames += 1
        self.on_frame(raw)

    def run(self) -> None:
        port = RealSc2GamePort(
            map_name="auto",
            sink=self._sink,
            game_time_limit=self.game_seconds,
            race=self.race,
            realtime=False,
            debug_spawn_units=self.debug_spawn_units,
            debug_cheats=self.debug_cheats,
        )
        self.port = port
        print(f"Starting real {self.name} E2E smoke...")
        port.start()
        failed: list[str] = []
        for name, predicate in self._assertions:
            if not predicate(self):
                failed.append(name)
        if failed:
            raise AssertionError(f"{self.name} FAIL: {', '.join(failed)}")
        print(f"E2E {self.name.upper()} PASS")
