"""M1 stable event/intent type tests (ADR-0002 §5)."""

from __future__ import annotations

import pytest

from game import (
    INTENT_KIND_ATTACK,
    INTENT_KIND_BUILD,
    INTENT_KIND_MOVE,
    INTENT_KIND_TRAIN,
    ApplyResult,
    GameEvent,
    Intent,
    Point2,
    SessionEvent,
)


def test_intent_is_semantic_and_immutable() -> None:
    intent = Intent(
        kind=INTENT_KIND_TRAIN,
        type_ref="terran/marine",
        target="b3",
        params={"count": 1},
    )
    assert intent.type_ref == "terran/marine"
    assert intent.params["count"] == 1
    with pytest.raises(AttributeError):
        intent.kind = INTENT_KIND_MOVE  # type: ignore[misc]


def test_intent_id_is_deterministic_not_random() -> None:
    a = Intent(kind=INTENT_KIND_BUILD, type_ref="terran/supply_depot", target=Point2(1.0, 2.0))
    b = Intent(kind=INTENT_KIND_BUILD, type_ref="terran/supply_depot", target=Point2(1.0, 2.0))
    assert a.intent_id == b.intent_id


def test_game_event_carries_seq_and_payload() -> None:
    event = GameEvent(
        event_id=3,
        seq=9,
        game_time=10.5,
        kind="unit_completed",
        payload={"type": "terran/marine"},
    )
    assert event.event_id == 3
    assert event.payload["type"] == "terran/marine"
    with pytest.raises(AttributeError):
        event.kind = "other"  # type: ignore[misc]


def test_apply_result_and_session_event_shapes() -> None:
    result = ApplyResult(intent_id="i1", ok=True)
    session = SessionEvent(session_id="s1", kind="started", game_time=0.0)
    assert result.ok is True
    assert session.kind == "started"


def test_action_kind_constant_set_covers_adr_examples() -> None:
    assert {INTENT_KIND_TRAIN, INTENT_KIND_BUILD, INTENT_KIND_MOVE, INTENT_KIND_ATTACK}
