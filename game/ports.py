"""Game-side ports shared by driver and runtime.

Why these protocols live in `game`: ADR-0001/0025/0026 require `driver` to depend
only on `game`, and require `runtime` never to import `driver`. The only place
both sides may import the GamePort contract is therefore the `game` package.

A2 note: `RuntimeSink` was deleted with the unwired runtime sink layer. `LivePipeline`
types its port as GamePort, so the four members it actually reads (map_geometry,
last_result, last_apply_errors, consume_events) belong in this contract - not in a
concrete driver class the pipeline should not know about.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from .events import ApplyResult, GameEvent, Intent
from .state import RawGameState


@runtime_checkable
class GamePort(Protocol):
    """The surface through which the game is stepped and read (ADR-0026 §1-2)."""

    # Read-only frame/diagnostic data the pipeline consumes every frame.
    map_geometry: dict[str, Any] | None
    last_result: str | None
    last_apply_errors: list[dict[str, Any]]

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def submit_intents(self, intents: Sequence[Intent]) -> Sequence[ApplyResult]:
        """Queue intents; they take effect on the next step, never the current one."""
        ...

    def events(self, cursor: int) -> Sequence[GameEvent]:
        """Return event increment starting after `cursor`."""
        ...

    def consume_events(self) -> list[GameEvent]:
        """Drain the driver event buffer at a frame boundary (ADR-0035)."""
        ...

    def read(self) -> RawGameState | None:
        """Offline probing / tests / explicit cache read. Not the runtime pull path."""
        ...
