"""T25: StrategyAdmin's host boundary is explicit and a minimal host can drive it."""

from __future__ import annotations

import ast
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from core.service_context import StrategyConfig, StrategyContext
from core.strategy_admin import StrategyAdmin
from flow.editor import EditResult, FlowEditor
from flow.module_library import load_builtin_strategies
from flow.schemas import FlowAssembly, StrategySpec
from game import GameCatalog
from mechanics import get_mechanics

ROOT = Path(__file__).resolve().parents[2]
CATALOG = GameCatalog.load_all()
STRATEGY_ADMIN = ROOT / "core" / "strategy_admin.py"
SERVICE_CONTEXT = ROOT / "core" / "service_context.py"

CONTEXT_MEMBERS = {
    "editor",
    "config",
    "_flow_reload_error",
    "_last_assembly_json",
    "_next_reload_attempt",
    "_reload_flow",
}
CONFIG_MEMBERS = {"strategy_instance_id", "group_id"}
BOOKKEEPING_MEMBERS = {"_flow_reload_error", "_last_assembly_json", "_next_reload_attempt"}


class TinyConfig:
    strategy_instance_id = "main"
    group_id = "main_group"


class TinyCompiler:
    def __init__(self) -> None:
        self.strategies: dict[str, StrategySpec] = {}


class TinyGate:
    def __init__(self) -> None:
        self.compiler = TinyCompiler()


class TinyEditor(FlowEditor):
    """Real FlowEditor gate plus a controlled successful edit for bookkeeping tests."""

    def __init__(self, assembly: FlowAssembly) -> None:
        super().__init__(assembly, CATALOG, get_mechanics("terran"))
        self.applied: list[dict[str, Any]] = []
        self.patches: list[dict[str, Any]] = []

    def apply_patch(self, patch: dict[str, Any]) -> EditResult:
        self.applied.append(patch)
        self.patches.append(patch)
        # Simulate a successful edit that changed the assembly.
        self.assembly = FlowAssembly.model_validate({**self.assembly.model_dump(), "id": "patched"})
        return EditResult(ok=True, assembly=self.assembly)


@dataclass
class TinyHost:
    """Minimal StrategyContext host: editor/config/bookkeeping and _reload_flow only."""

    editor: TinyEditor | None = None
    config: TinyConfig = field(default_factory=TinyConfig)
    _flow_reload_error: str | None = None
    _last_assembly_json: str = ""
    _next_reload_attempt: float = 0.0
    reload_calls: int = 0

    def _reload_flow(self) -> None:
        self.reload_calls += 1


def _assembly() -> FlowAssembly:
    return FlowAssembly(id="tiny", race="terran", groups=[], strategy_instances=[])


def _builtin_spec() -> StrategySpec:
    return next(iter(load_builtin_strategies().values()))


def test_strategy_admin_takes_the_explicit_context_not_any() -> None:
    hints = typing.get_type_hints(StrategyAdmin.__init__)
    assert hints["pipeline"] is StrategyContext
    assert hints["pipeline"] is not typing.Any


def test_host_slot_and_apply_patch_annotations_are_explicit() -> None:
    tree = ast.parse(STRATEGY_ADMIN.read_text(encoding="utf-8"))
    admin = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "StrategyAdmin")
    init = next(node for node in admin.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
    host_assignments = [
        statement
        for statement in ast.walk(init)
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Attribute)
    ]
    slots = {
        statement.target.attr: statement
        for statement in host_assignments
        if isinstance(statement.target, ast.Attribute)
    }
    assert ast.unparse(slots["_p"].annotation) == "StrategyContext"

    apply_patch = next(node for node in admin.body if isinstance(node, ast.FunctionDef) and node.name == "apply_patch")
    assert apply_patch.returns is not None
    assert ast.unparse(apply_patch.returns) == "EditResult"


def test_protocol_declares_exactly_the_consumed_members() -> None:
    # AST inspection keeps this test on the project's Python 3.12 floor (no 3.13 typing API).
    tree = ast.parse(SERVICE_CONTEXT.read_text(encoding="utf-8"))
    protocols = {
        node.name: node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name in {StrategyContext.__name__, StrategyConfig.__name__}
    }
    assert set(protocols) == {StrategyContext.__name__, StrategyConfig.__name__}

    context = protocols[StrategyContext.__name__]
    methods = {item.name for item in context.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}
    annotated = {
        item.target.id for item in context.body if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
    }
    assert methods | annotated == CONTEXT_MEMBERS
    assert annotated == BOOKKEEPING_MEMBERS, "reload bookkeeping must stay writable attributes"

    config = protocols[StrategyConfig.__name__]
    config_props = {item.name for item in config.body if isinstance(item, ast.FunctionDef)}
    assert config_props == CONFIG_MEMBERS


def test_register_works_before_the_editor_is_ready() -> None:
    host = TinyHost()
    admin = StrategyAdmin(host)  # setup order: admin exists before _setup_editor
    spec = _builtin_spec().model_copy(update={"id": "tiny_custom"})

    result = admin.register_strategy(spec)

    assert result == {"ok": True, "strategy_id": "tiny_custom"}
    assert "tiny_custom" in admin.all_strategies()
    assert admin.custom_strategies["tiny_custom"].id == "tiny_custom"


def test_successful_patch_reloads_and_updates_bookkeeping() -> None:
    editor = TinyEditor(_assembly())
    host = TinyHost(editor=editor, _last_assembly_json="old", _next_reload_attempt=99.0)
    admin = StrategyAdmin(host)

    result = admin.apply_patch({"op": "set_param", "instance_id": "x", "path": "p", "value": 1})

    assert result.ok
    assert host.reload_calls == 1
    assert host._last_assembly_json == editor.assembly.model_dump_json()
    assert host._next_reload_attempt == 0.0
    assert host._flow_reload_error is None


def test_failed_reload_rolls_back_assembly_and_bookkeeping(monkeypatch: pytest.MonkeyPatch) -> None:
    editor = TinyEditor(_assembly())
    before = editor.assembly.model_dump_json()
    host = TinyHost(editor=editor, _last_assembly_json="stale", _next_reload_attempt=99.0)

    def failing_reload() -> None:
        host.reload_calls += 1
        raise RuntimeError("boom")

    monkeypatch.setattr(host, "_reload_flow", failing_reload)
    admin = StrategyAdmin(host)

    result = admin.apply_patch({"op": "set_param", "instance_id": "x", "path": "p", "value": 1})

    assert not result.ok
    assert result.errors and result.errors[0].startswith("reload failed: RuntimeError: boom")
    assert editor.assembly.model_dump_json() == before, "assembly must be rolled back to before the patch"
    assert host._last_assembly_json == before
    assert host._next_reload_attempt == 0.0
    assert host._flow_reload_error is not None and "RuntimeError: boom" in host._flow_reload_error
    assert host.reload_calls == 1
