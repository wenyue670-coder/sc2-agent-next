"""LivePipeline frame-level wiring test (004 remediation, phase 1b).

This is the offline proxy for the real-machine E2E: one full ``on_raw_state`` frame with
captured map geometry must produce an Intent whose target is a real map coordinate, not
Point2(0, 0).  It fails if any link of geometry -> MapModel -> SpatialIndex -> atom ->
Intent is unplugged.
"""

from __future__ import annotations

from typing import Any, cast

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2, RawGameState
from game.events import ApplyResult, Intent
from game.state import PlayerState, UnitInstance

MAIN_START = (30.0, 30.0)
ENEMY_START = (170.0, 170.0)


class FakePort:
    """Minimal GamePort stand-in: captured geometry plus an intent recorder."""

    def __init__(self, geometry: dict[str, Any] | None) -> None:
        self.map_geometry = geometry
        self.submitted: list[Intent] = []
        self.last_result: str | None = None

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        self.submitted.extend(intents)
        return [ApplyResult(intent_id=i.intent_id or "", ok=True) for i in intents]


def _geometry() -> dict[str, Any]:
    """Real burnysc2 shape: start_locations = enemy starts only, own start separate."""
    return {
        "map_size": {"width": 200, "height": 200},
        "playable_area": {"tl": {"x": 8, "y": 8}, "br": {"x": 192, "y": 192}},
        "pathing": [[1] * 25 for _ in range(25)],
        "pathing_step": 8,
        "height": [[100.0] * 25 for _ in range(25)],
        "height_step": 8,
        "player_start_location": {"x": MAIN_START[0], "y": MAIN_START[1]},
        "start_locations": [{"x": ENEMY_START[0], "y": ENEMY_START[1]}],
        "mineral_fields": [{"x": 44.0, "y": 44.0}],
        "vespene_geysers": [{"x": 46.0, "y": 46.0}, {"x": 154.0, "y": 154.0}],
    }


def _raw(seq: int) -> RawGameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"scv{i}",
            type_ref="terran/scv",
            owner=0,
            pos=Point2(MAIN_START[0] + i, MAIN_START[1]),
            hp=45,
            hp_max=45,
        )
        for i in range(4)
    )
    return RawGameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="terran", minerals=50, vespene=0, supply_used=4, supply_cap=15)},
        units=units,
        buildings=(),
        map_layers={},
    )


def _pipeline(geometry: dict[str, Any] | None) -> tuple[LivePipeline, FakePort]:
    pipeline = LivePipeline(
        config=LivePipelineConfig(
            race="terran",
            strategy_ref="worker_rush",
            group_type_ref="terran/scv",
            group_min=1,
            group_target=4,
            group_max=4,
        )
    )
    port = FakePort(geometry)
    # The pipeline only needs the GamePort surface (map_geometry + submit_intents); it is
    # annotated with the concrete driver class, so a stand-in needs a cast.
    pipeline.port = cast(Any, port)
    return pipeline, port


def test_frame_with_geometry_submits_a_real_target() -> None:
    pipeline, port = _pipeline(_geometry())
    for seq in range(1, 4):  # frame 1 arms the timer, later frames emit
        pipeline.on_raw_state(_raw(seq))

    assert pipeline._map_model is not None, "map model must be built from captured geometry"
    assert pipeline._tactical is not None
    assert port.submitted, "worker_rush must reach the driver"
    attack = next((i for i in port.submitted if i.kind == "attack"), None)
    assert attack is not None
    assert isinstance(attack.target, Point2)
    assert attack.target != Point2(0, 0)
    assert attack.target.distance(Point2(*ENEMY_START)) <= 2.0, attack.target
    assert attack.unit_refs, "an Intent without units is a silent no-op"


def test_group_anchor_is_our_base_not_the_map_origin() -> None:
    pipeline, _ = _pipeline(_geometry())
    pipeline.on_raw_state(_raw(1))
    assert pipeline._last_enriched is not None
    anchor = pipeline._group_anchor(pipeline._last_enriched)
    assert anchor.distance(Point2(*MAIN_START)) <= 2.0, anchor


def test_frame_without_geometry_submits_nothing_instead_of_origin_commands() -> None:
    pipeline, port = _pipeline(None)
    for seq in range(1, 4):
        pipeline.on_raw_state(_raw(seq))
    assert pipeline._map_model is None
    assert [i for i in port.submitted if i.kind == "attack"] == []


def test_tactical_is_rebound_to_the_latest_frame() -> None:
    pipeline, _ = _pipeline(_geometry())
    pipeline.on_raw_state(_raw(1))
    first = pipeline._tactical
    pipeline.on_raw_state(_raw(2))
    assert pipeline._tactical is first, "the model is per game, not per frame"
    assert pipeline._tactical is not None and pipeline._tactical.seq == 2
