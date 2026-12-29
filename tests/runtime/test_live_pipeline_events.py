"""LivePipeline event wiring test (ADR-0033).

Offline proxy for the real-machine event scenario: a hostile standing next to our workers
and hitting one of them must reach the running strategy as events. Explicit cancellation
arrives as user_cancel, while a per-unit handoff arrives as unit_taken_over. Fails if the tracker, the executor argument or the accumulation
is unplugged.
"""

from __future__ import annotations

from typing import Any, cast

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2, RawGameState
from game.events import ApplyResult
from game.state import PlayerState, UnitInstance
from runtime.event_source import (
    EVENT_ENGAGED,
    EVENT_ENGAGEMENT_STARTED,
    EVENT_TOOK_DAMAGE,
    EVENT_UNIT_LOST,
    EVENT_UNIT_TAKEN_OVER,
    EVENT_USER_CANCEL,
)

MAIN_START = (30.0, 30.0)
ENEMY_START = (170.0, 170.0)


class FakePort:
    def __init__(self, geometry: dict[str, Any] | None) -> None:
        self.map_geometry = geometry
        self.last_apply_errors: list[dict[str, Any]] = []
        # RealSc2GamePort gained this when run_game's return value stopped being discarded.
        self.last_result: str | None = None
        self.submitted: list[Any] = []

    def consume_events(self) -> list[Any]:
        """No driver event buffer in the fake: the pipeline must tolerate empty frames."""
        return []

    def submit_intents(self, intents: Any) -> list[ApplyResult]:
        self.submitted.extend(intents)
        return [ApplyResult(intent_id=i.intent_id or "", ok=True) for i in intents]


def _geometry() -> dict[str, Any]:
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


def _worker(ref: str, offset: float, hp: float = 45.0, orders: tuple[dict, ...] = ()) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref="terran/scv",
        owner=0,
        pos=Point2(MAIN_START[0] + offset, MAIN_START[1]),
        hp=hp,
        hp_max=45.0,
        orders=orders,
    )


def _raw(
    seq: int,
    *,
    workers: tuple[UnitInstance, ...] | None = None,
    hostile_at: tuple[float, float] | None = None,
) -> RawGameState:
    units = workers if workers is not None else tuple(_worker(f"scv{i}", float(i)) for i in range(4))
    if hostile_at is not None:
        units = units + (
            UnitInstance(
                unit_ref="z1",
                type_ref="zerg/zergling",
                owner=1,
                pos=Point2(*hostile_at),
                hp=35,
                hp_max=35,
            ),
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


def _pipeline() -> tuple[LivePipeline, FakePort]:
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
    port = FakePort(_geometry())
    pipeline.port = cast(Any, port)
    return pipeline, port


def _observed(pipeline: LivePipeline) -> set[str]:
    assert pipeline.executor is not None
    return set(pipeline.executor.strategies[pipeline.config.strategy_instance_id].observed_events)


def test_peaceful_frames_produce_no_combat_events() -> None:
    pipeline, _ = _pipeline()
    for seq in range(1, 4):
        pipeline.on_raw_state(_raw(seq))
    assert _observed(pipeline) == set()
    assert pipeline._latest_events is not None
    assert pipeline._latest_events.unit_events == {}


def test_hostile_contact_and_damage_reach_the_strategy() -> None:
    pipeline, _ = _pipeline()
    pipeline.on_raw_state(_raw(1))
    # A zergling walks into our base: contact, then it bites scv0.
    pipeline.on_raw_state(_raw(2, hostile_at=(MAIN_START[0] + 3.0, MAIN_START[1])))
    wounded = (_worker("scv0", 0.0, hp=20.0),) + tuple(_worker(f"scv{i}", float(i)) for i in range(1, 4))
    pipeline.on_raw_state(_raw(3, workers=wounded, hostile_at=(MAIN_START[0] + 3.0, MAIN_START[1])))

    observed = _observed(pipeline)
    assert EVENT_ENGAGED in observed
    assert EVENT_ENGAGEMENT_STARTED in observed
    assert EVENT_TOOK_DAMAGE in observed

    events = pipeline._latest_events
    assert events is not None
    assert EVENT_TOOK_DAMAGE in events.unit_events["scv0"]
    assert EVENT_TOOK_DAMAGE not in events.unit_events.get("scv1", frozenset())


def test_unit_death_is_reported_before_the_pool_drops_it() -> None:
    """Order matters: the pool sync removes dead units, so the diff must run first."""
    pipeline, _ = _pipeline()
    pipeline.on_raw_state(_raw(1))
    survivors = tuple(_worker(f"scv{i}", float(i)) for i in range(1, 4))
    pipeline.on_raw_state(_raw(2, workers=survivors))
    assert EVENT_UNIT_LOST in _observed(pipeline)


def test_events_are_exposed_to_the_cockpit_payload() -> None:
    pipeline, _ = _pipeline()
    pipeline.on_raw_state(_raw(1))
    payload = pipeline.on_raw_state(_raw(2, hostile_at=(MAIN_START[0] + 2.0, MAIN_START[1])))
    flow = payload["flow"]
    assert EVENT_ENGAGED in flow["events"]["frame"]
    assert flow["events"]["units"], "per-unit events must be visible to the UI"
    assert any(EVENT_ENGAGED in st["observed_events"] for st in flow["strategies"])


def test_user_takeover_of_a_leased_unit_only_notifies_the_strategy() -> None:
    pipeline, _ = _pipeline()
    pipeline.on_raw_state(_raw(1))  # creates and binds the group
    assert _observed(pipeline) == set()
    # An order nobody asked for on a leased worker = the user grabbed it (ADR-0006 §7).
    taken = (_worker("scv0", 0.0, orders=({"ability": "SMART", "target": None},)),) + tuple(
        _worker(f"scv{i}", float(i)) for i in range(1, 4)
    )
    pipeline.on_raw_state(_raw(2, workers=taken))
    assert EVENT_UNIT_TAKEN_OVER in _observed(pipeline)
    assert EVENT_USER_CANCEL not in _observed(pipeline)
    assert pipeline.pool is not None and "scv0" in pipeline.pool.user_leased
    assert pipeline.executor is not None
    assert pipeline.executor.strategies["main"].status == "RUNNING"


def test_cancel_production_does_not_cancel_unrelated_strategies() -> None:
    pipeline, _ = _pipeline()
    pipeline.on_raw_state(_raw(1))
    result = pipeline.cancel_production(["scv0"])
    assert result["ok"] is True
    assert EVENT_USER_CANCEL not in _observed(pipeline)
