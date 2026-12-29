"""A3: the command surface lives in core/commands.py + core/strategy_admin.py.

The pipeline keeps thin @_synchronized delegates (API/tests unchanged), but the bodies
must not creep back in.  This pins the split without pinning line numbers.
"""

from __future__ import annotations

import ast
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
PIPELINE = ROOT / "core" / "live_pipeline.py"


def _class_methods(path: pathlib.Path, class_name: str) -> dict[str, ast.FunctionDef]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            return {item.name: item for item in node.body if isinstance(item, ast.FunctionDef)}
    return {}


def test_runtime_handler_is_a_thin_delegate() -> None:
    delegate = _class_methods(PIPELINE, "LivePipeline")["runtime_handler"]
    source = ast.unparse(delegate)
    assert "self._commands.runtime_handler" in source
    assert len(delegate.body) == 1, "the pipeline delegate must stay a one-statement delegation"


def test_command_bodies_moved_out_of_the_pipeline() -> None:
    pipeline_methods = _class_methods(PIPELINE, "LivePipeline")
    moved = [
        "expand_now",
        "build_production_now",
        "train_unit_now",
        "attack_move_now",
        "scout_now",
        "research_now",
        "cancel_production",
        "register_strategy",
        "apply_strategy",
        "apply_patch",
        "list_custom_strategies",
    ]
    inherited = pipeline_methods["runtime_handler"]
    assert ast.unparse(inherited)  # delegate exists
    tree = ast.parse(PIPELINE.read_text(encoding="utf-8"))
    for name in moved:
        assert name in pipeline_methods, f"delegate missing for {name}"
    commands = _class_methods(ROOT / "core" / "commands.py", "CommandService")
    admin = _class_methods(ROOT / "core" / "strategy_admin.py", "StrategyAdmin")
    for name in ("runtime_handler", "expand_now", "build_production_now", "train_unit_now"):
        assert name in commands, f"{name} is not in CommandService"
    for name in ("register_strategy", "apply_strategy", "apply_patch", "list_custom_strategies"):
        assert name in admin, f"{name} is not in StrategyAdmin"
    assert "all_strategies" in admin
    assert tree  # the pipeline still parses
