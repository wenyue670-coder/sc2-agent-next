"""B4: flow reload is transactional and a failed strategy can really be restarted.

Offline equivalent of the real-match bug: the player says "前压", the army dies, the
strategy fails with on_exit="release", the group becomes terminal, and every later
"前压" answers ok=True while nothing runs.  These tests drive the actual LivePipeline
with fake frames, so a rollback/retry regression fails here instead of in a match.
"""

from __future__ import annotations

from typing import Any
from unittest import mock

from core.live_pipeline import LivePipeline, LivePipelineConfig
from flow.schemas import GroupSpec
from game import Point2, RawGameState
from game.state import PlayerState, UnitInstance

BIO_PUSH_PARAMS = {
    "min_marines": 8,
    "min_medivacs": 1,
    "target_region": "enemy_natural",
    "hold_region": "ramp",
    "unit_type": "terran/scv",
}


class FakePort:
    """The minimum LivePipeline consumes from a port; no SC2 involved."""

    def __init__(self) -> None:
        self.map_geometry: dict[str, Any] | None = None
        self.last_result: str | None = None
        self.last_apply_errors: list[dict[str, Any]] = []
        self.submitted: list[Any] = []

    def submit_intents(self, intents: Any) -> list[Any]:
        self.submitted.extend(intents)
        return []

    def consume_events(self) -> list[Any]:
        return []


def _pipeline(strategy_ref: str = "bio_push") -> tuple[LivePipeline, FakePort]:
    pipeline = LivePipeline(
        config=LivePipelineConfig(
            strategy_ref=strategy_ref,
            group_type_ref="terran/scv",
            group_min=1,
            group_target=3,
            group_max=3,
            macro_enabled=False,
        )
    )
    port = FakePort()
    pipeline.port = port  # type: ignore[assignment]
    return pipeline, port


def _wired(pipeline: LivePipeline) -> tuple[Any, Any, Any]:
    assert pipeline.executor is not None and pipeline.groups is not None and pipeline.editor is not None
    return pipeline.executor, pipeline.groups, pipeline.editor


def _raw(seq: int, scv_count: int) -> RawGameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"w{index}",
            type_ref="terran/scv",
            owner=0,
            pos=Point2(30.0 + index, 30.0),
            hp=45,
            hp_max=45,
        )
        for index in range(scv_count)
    )
    return RawGameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={
            0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=scv_count, supply_cap=14)
        },
        units=units,
        buildings=(),
        map_layers={},
    )


def test_failed_strategy_can_be_restarted_after_its_group_was_released() -> None:
    pipeline, _port = _pipeline()
    executor, groups, _editor = _wired(pipeline)
    pipeline.on_raw_state(_raw(1, 3))
    assert executor.strategies["main"].status == "RUNNING"
    assert groups.groups["main_group"].status == "active"

    pipeline.on_raw_state(_raw(2, 0))  # all workers died
    assert executor.strategies["main"].status == "FAILED"
    assert groups.groups["main_group"].status == "released"

    patch = {
        "op": "attach_strategy",
        "instance_id": "main",
        "strategy_ref": "bio_push",
        "bindings": {"main": "main_group"},
        "params": dict(BIO_PUSH_PARAMS),
    }
    result = pipeline.apply_patch(patch)
    assert result.ok, result.errors
    assert executor.strategies["main"].status == "RUNNING"
    assert groups.groups["main_group"].status == "active"

    pipeline.on_raw_state(_raw(3, 3))  # reinforcements arrive
    assert len(groups.groups["main_group"].leased_units) == 3


def test_failed_reload_rolls_the_assembly_back_and_is_visible() -> None:
    pipeline, _port = _pipeline()
    executor, _groups, editor = _wired(pipeline)
    pipeline.on_raw_state(_raw(1, 3))
    before = editor.assembly.model_dump_json()

    # The main group is active; a second strategy cannot bind the same group.
    result = pipeline.apply_patch(
        {
            "op": "attach_strategy",
            "instance_id": "second",
            "strategy_ref": "hold_ramp",
            "bindings": {"main": "main_group"},
            "params": {"hold_region": "ramp", "min_units": 8},
        }
    )
    assert result.ok is False
    assert result.errors, "a rejected patch must explain why"
    assert editor.assembly.model_dump_json() == before
    assert "second" not in executor.strategies
    reload_errors = [error for error in pipeline.apply_errors_provider() if error.get("kind") == "flow_reload"]
    assert reload_errors, "reload failures must reach /api/health, not only the log"


def test_frame_driven_reload_failure_is_retried_after_cooldown() -> None:
    pipeline, _port = _pipeline(strategy_ref="")
    _executor, _groups, editor = _wired(pipeline)
    editor.assembly.groups.append(GroupSpec(group_id="g2"))
    attempts = {"count": 0}

    def _boom(self: LivePipeline) -> None:
        attempts["count"] += 1
        raise RuntimeError("simulated reload failure")

    with mock.patch.object(LivePipeline, "_reload_flow", _boom):
        pipeline.on_raw_state(_raw(1, 0))
        assert attempts["count"] == 1, "a changed assembly must attempt a reload"
        assert pipeline._last_assembly_json != editor.assembly.model_dump_json()
        pipeline.on_raw_state(_raw(2, 0))
        assert attempts["count"] == 1, "a failed reload must not retry on the next frame"
        pipeline.on_raw_state(_raw(4, 0))
        assert attempts["count"] == 2, "it must retry after the cooldown"
    assert pipeline._flow_reload_error
