"""Explicit typed boundary for CommandService (T24).

``CommandService`` used to hold its host as ``Any``.  This module declares exactly what the
command surface and player-order helpers read: eleven attributes (AST /
grep), nothing copied wholesale from ``LivePipelineConfig``.  ``LivePipeline`` still owns the
lock and the thin delegates; this is the first step of an explicit boundary, not a claim that
the runtime coupling is gone.

Why read-only properties: ``LivePipeline`` stores writable dataclass fields, and a protocol
with writable attributes would demand type invariance (which would reject the narrower
``LivePipelineConfig`` where the commands only need a small ``CommandConfig`` view).  The
optional collaborators keep their existing ``None`` contracts, exactly as the commands handle
them today.

This module must not import ``core.live_pipeline`` (circular import); the compatibility check
runs in the other direction, in mypy.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from core.macro_queue import MacroQueue
from flow.editor import FlowEditor
from game import GameCatalog, GameState
from game.events import Intent
from game.ports import GamePort
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.takeover import TakeoverLedger
from runtime.unit_pool import UnitPool
from runtime.user_takeover import UserTakeoverDetector


class CommandConfig(Protocol):
    """The only config fields ``core/commands.py`` reads (checked against its source)."""

    @property
    def race(self) -> str: ...

    @property
    def strategy_instance_id(self) -> str: ...

    @property
    def group_id(self) -> str: ...

    @property
    def worker_target(self) -> int: ...

    @property
    def min_marines(self) -> int: ...


class CommandContext(Protocol):
    """The command service boundary, including the player-order return ledger.

    State that the command surface only reads may be ``None`` (``port``/``pool``/``groups``/
    ``executor``/``_last_enriched``/``on_intents_submitted``), matching the existing checks in
    ``core/commands.py``.  ``takeover_detector`` and ``_macro_queue`` are always present.
    """

    @property
    def config(self) -> CommandConfig: ...

    @property
    def catalog(self) -> GameCatalog: ...

    @property
    def port(self) -> GamePort | None: ...

    @property
    def pool(self) -> UnitPool | None: ...

    @property
    def groups(self) -> GroupManager | None: ...

    @property
    def executor(self) -> FlowRuntimeExecutor | None: ...

    @property
    def takeover_detector(self) -> UserTakeoverDetector: ...

    @property
    def on_intents_submitted(self) -> Callable[[list[Intent]], None] | None: ...

    @property
    def _last_enriched(self) -> GameState | None: ...

    @property
    def _macro_queue(self) -> MacroQueue: ...

    @property
    def _takeover(self) -> TakeoverLedger: ...


class StrategyConfig(Protocol):
    """The only config fields ``core/strategy_admin.py`` reads."""

    @property
    def strategy_instance_id(self) -> str: ...

    @property
    def group_id(self) -> str: ...


class StrategyContext(Protocol):
    """Explicit boundary for ``StrategyAdmin`` (T25).

    ``editor`` is the real editor (or ``None`` before ``_setup_editor`` runs, so
    ``all_strategies()`` must not require it).  The three reload bookkeeping attributes are
    intentionally **writable**: a failed reload rolls the assembly and these values back.
    The pipeline keeps its lock; the admin copies no lock of its own.
    """

    @property
    def editor(self) -> FlowEditor | None: ...

    @property
    def config(self) -> StrategyConfig: ...

    _flow_reload_error: str | None
    _last_assembly_json: str
    _next_reload_attempt: float

    def _reload_flow(self) -> None: ...
