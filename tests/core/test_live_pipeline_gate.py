"""B8: startup and reload compile through the same submission gate as live patches.

Before this, startup used a bare ``FlowCompiler`` and reload used another one, while only
``FlowEditor.apply_patch`` ran the gate.  A strategy the gate would reject (or crash on,
like a dynamic type_ref) could therefore reach the executor by a different path.
"""

from __future__ import annotations

import pytest

from core.live_pipeline import LivePipeline, LivePipelineConfig
from flow.compiler import CompileError


def test_startup_with_dynamic_type_ref_strategy_passes_the_gate() -> None:
    pipeline = LivePipeline(
        config=LivePipelineConfig(strategy_ref="worker_rush", group_type_ref="terran/scv", macro_enabled=False)
    )
    assert pipeline._ir is not None
    editor = pipeline.editor
    assert editor is not None
    assert len(editor.assembly.strategy_instances) == 1


def test_unknown_strategy_ref_fails_at_startup() -> None:
    with pytest.raises(CompileError):
        LivePipeline(config=LivePipelineConfig(strategy_ref="does_not_exist", macro_enabled=False))


def test_reload_uses_the_gate_for_a_builtin_strategy() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig(strategy_ref=None, macro_enabled=False))
    editor = pipeline.editor
    assert editor is not None
    result = pipeline.apply_patch(
        {
            "op": "attach_strategy",
            "instance_id": "custom",
            "strategy_ref": "hold_ramp",
            "bindings": {"main": "main_group"},
            "params": {"hold_region": "ramp", "min_units": 8},
        }
    )
    assert result.ok, result.errors
    assert pipeline._ir is not None
    executor = pipeline.executor
    assert executor is not None
    assert "custom" in executor.strategies
