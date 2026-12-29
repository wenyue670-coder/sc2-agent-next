"""LivePipeline should not auto-attach a strategy by default (normal play)."""

from __future__ import annotations

from core.live_pipeline import LivePipeline, LivePipelineConfig


def test_default_config_has_no_auto_strategy() -> None:
    cfg = LivePipelineConfig()
    assert cfg.strategy_ref is None


def test_live_pipeline_builds_empty_assembly_without_strategy() -> None:
    pipeline = LivePipeline(config=LivePipelineConfig())
    assert pipeline._ir is None
    assert pipeline.editor is not None
    assert pipeline.editor.assembly.strategy_instances == []
