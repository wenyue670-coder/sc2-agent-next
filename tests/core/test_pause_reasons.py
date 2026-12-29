"""Pausing something that is not running must say why (005 失败可见性 family).

runtime_handler returned a bare {"ok": false}, which the cockpit renders as "操作失败" and
nothing more. Observed live: after 前压 attached bio_push and the strategy failed for want
of army units, pressing 暂停 told the player only that it had failed. The neighbouring
refill_group branch had always returned a reason; these two had not.
"""

from __future__ import annotations

from core.live_pipeline import LivePipeline, LivePipelineConfig


def _pipeline() -> LivePipeline:
    return LivePipeline(config=LivePipelineConfig(strategy_ref=None))


def test_pausing_with_no_strategy_says_so() -> None:
    result = _pipeline().runtime_handler({"op": "pause_strategy", "instance_id": "main"})
    assert result["ok"] is False
    assert "没有正在运行的策略" in result["error"], result
    assert "main" in result["error"], "naming the instance is what makes it actionable"


def test_resuming_with_no_strategy_says_so() -> None:
    result = _pipeline().runtime_handler({"op": "resume_strategy", "instance_id": "main"})
    assert result["ok"] is False
    assert result["error"], "a bare ok:false reaches the player as a blank '操作失败'"


def test_pausing_a_failed_strategy_reports_its_actual_status() -> None:
    """The live case: the strategy exists but has already failed, so pause cannot apply."""
    pipeline = _pipeline()
    assert pipeline.executor is not None
    from flow.compiler import compile_strategy
    from flow.module_library import BIO_PUSH

    assert pipeline.groups is not None
    pipeline.groups.create_group("G1", {}, [])
    state = pipeline.executor.attach("main", compile_strategy(BIO_PUSH, bindings={"main": "G1"}, seq=0), ["G1"])
    state.status = "FAILED"

    result = pipeline.runtime_handler({"op": "pause_strategy", "instance_id": "main"})
    assert result["ok"] is False
    assert result["status"] == "FAILED"
    assert "FAILED" in result["error"] and "RUNNING" in result["error"], result["error"]


def test_pausing_a_running_strategy_still_succeeds() -> None:
    pipeline = _pipeline()
    assert pipeline.executor is not None and pipeline.groups is not None
    from flow.compiler import compile_strategy
    from flow.module_library import BIO_PUSH

    pipeline.groups.create_group("G1", {}, [])
    pipeline.executor.attach("main", compile_strategy(BIO_PUSH, bindings={"main": "G1"}, seq=0), ["G1"])
    paused = pipeline.runtime_handler({"op": "pause_strategy", "instance_id": "main"})
    assert paused["ok"] is True
    resumed = pipeline.runtime_handler({"op": "resume_strategy", "instance_id": "main"})
    assert resumed["ok"] is True
