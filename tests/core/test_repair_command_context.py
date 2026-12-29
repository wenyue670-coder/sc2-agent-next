"""T24: CommandService's host boundary is explicit and a minimal host can drive it."""

from __future__ import annotations

import ast
import dataclasses
import typing
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from core.commands import CommandService
from core.live_pipeline import LivePipeline
from core.macro_queue import MacroQueue
from core.service_context import CommandConfig, CommandContext
from game import GameCatalog, GameState
from game.events import ApplyResult, GameEvent, Intent
from game.ports import GamePort
from game.state import RawGameState
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.takeover import TakeoverLedger
from runtime.unit_pool import UnitPool
from runtime.user_takeover import UserTakeoverDetector
from tests.support.repair_fixtures import state as fixture_state

ROOT = Path(__file__).resolve().parents[2]
COMMANDS = ROOT / "core" / "commands.py"
SERVICE_CONTEXT = ROOT / "core" / "service_context.py"

CONTEXT_MEMBERS = {
    "config",
    "catalog",
    "port",
    "pool",
    "groups",
    "executor",
    "takeover_detector",
    "on_intents_submitted",
    "_last_enriched",
    "_macro_queue",
    "_takeover",
}
CONFIG_MEMBERS = {"race", "strategy_instance_id", "group_id", "worker_target", "min_marines"}


class TinyConfig:
    """Small config host: only the fields the command surface reads."""

    race = "terran"
    strategy_instance_id = "main"
    group_id = "main_group"
    worker_target = 20
    min_marines = 8


class RecordingPort:
    """A GamePort with no game behind it; records what CommandService would submit."""

    map_geometry: dict[str, object] | None = None
    last_result: str | None = None
    last_apply_errors: list[dict[str, object]] = []

    def __init__(self) -> None:
        self.submitted: list[list[Intent]] = []

    def start(self) -> None:
        return None

    def stop(self) -> None:
        return None

    def submit_intents(self, intents: typing.Sequence[Intent]) -> typing.Sequence[ApplyResult]:
        self.submitted.append(list(intents))
        return []

    def events(self, cursor: int) -> typing.Sequence[GameEvent]:
        return []

    def consume_events(self) -> list[GameEvent]:
        return []

    def read(self) -> RawGameState | None:
        return None


@dataclass(slots=True)
class TinyHost:
    """Minimal CommandContext host, including player-order ownership bookkeeping."""

    config: TinyConfig = field(default_factory=TinyConfig)
    catalog: GameCatalog = field(default_factory=GameCatalog.load_all)
    port: GamePort | None = None
    pool: UnitPool | None = field(default_factory=UnitPool)
    groups: GroupManager | None = None
    executor: FlowRuntimeExecutor | None = None
    takeover_detector: UserTakeoverDetector = field(default_factory=UserTakeoverDetector)
    on_intents_submitted: Callable[[list[Intent]], None] | None = None
    _last_enriched: GameState | None = None
    _macro_queue: MacroQueue = field(default_factory=MacroQueue)
    _takeover: TakeoverLedger = field(default_factory=TakeoverLedger)

    def __post_init__(self) -> None:
        if self.groups is None:
            assert self.pool is not None
            self.groups = GroupManager(self.pool)
        if self.executor is None:
            assert self.groups is not None
            self.executor = FlowRuntimeExecutor(self.groups, catalog=self.catalog)


def test_command_service_takes_the_explicit_context_not_any() -> None:
    hints = typing.get_type_hints(CommandService.__init__)
    assert hints["pipeline"] is CommandContext
    assert hints["pipeline"] is not typing.Any


def test_the_host_slot_is_annotated_as_the_context() -> None:
    tree = ast.parse(COMMANDS.read_text(encoding="utf-8"))
    service = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "CommandService")
    init = next(node for node in service.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
    annotated = [
        statement
        for statement in ast.walk(init)
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Attribute)
    ]
    slots = {statement.target.attr: statement for statement in annotated if isinstance(statement.target, ast.Attribute)}
    assert ast.unparse(slots["_p"].annotation) == "CommandContext"


def test_context_protocol_declares_exactly_the_consumed_members() -> None:
    # Public AST inspection works on the project's Python 3.12 floor as well as 3.14.
    # A separate existing test requires every declared member to be a read-only property.
    tree = ast.parse(SERVICE_CONTEXT.read_text(encoding="utf-8"))
    protocols = {
        node.name: {member.name for member in node.body if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name in {CommandContext.__name__, CommandConfig.__name__}
    }
    assert protocols[CommandContext.__name__] == CONTEXT_MEMBERS
    assert protocols[CommandConfig.__name__] == CONFIG_MEMBERS


def test_protocol_members_are_read_only_properties() -> None:
    tree = ast.parse(SERVICE_CONTEXT.read_text(encoding="utf-8"))
    protocols = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name in {"CommandConfig", "CommandContext"}
    }
    assert set(protocols) == {"CommandConfig", "CommandContext"}
    for name, node in protocols.items():
        members = [item for item in node.body if isinstance(item, ast.FunctionDef)]
        assert members, f"{name} must declare properties"
        for member in members:
            decorators = [ast.unparse(decorator) for decorator in member.decorator_list]
            assert "property" in decorators, f"{name}.{member.name} must be a read-only property"


def test_live_pipeline_still_has_every_context_attribute() -> None:
    fields = {item.name for item in dataclasses.fields(LivePipeline)}
    assert fields >= CONTEXT_MEMBERS


def test_minimal_host_can_queue_a_macro_command() -> None:
    host = TinyHost()
    host.port = RecordingPort()
    host._last_enriched = fixture_state(buildings=[])
    service = CommandService(host)

    result = service.runtime_handler({"op": "macro_command", "command": "build_supply"})

    assert result == {
        "ok": True,
        "queued": True,
        "action": "build_supply",
        "message": "已排队：条件满足后自动补供给",
    }
    entries = host._macro_queue.entries()
    assert entries and entries[-1]["command"] == "build_supply"
    assert host.port.submitted == []
