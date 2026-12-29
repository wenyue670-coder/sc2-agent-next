"""A5: a failing high-frequency command must be reported, not silently drop the batch.

Before this, one raising intent escaped the drain loop into the frame-level
``except Exception``: remaining intents were dropped, and the error never reached
``last_apply_errors`` (so /api/health and the cockpit showed nothing).
"""

from __future__ import annotations

import asyncio
import queue

import pytest

from driver.real_game_port import _point, drain_intents
from game.coordinates import Point2
from game.events import Intent


def _intent(kind: str = "move") -> Intent:
    return Intent(kind=kind, unit_refs=("1",), target=Point2(1.0, 2.0), reason="test")


def test_drain_reports_one_failure_and_keeps_applying_the_rest() -> None:
    pending: queue.Queue[Intent] = queue.Queue()
    intents = [_intent("move"), _intent("attack"), _intent("stop")]
    for intent in intents:
        pending.put(intent)
    applied: list[Intent] = []
    errors: list[tuple[Intent, str]] = []

    async def apply(intent: Intent) -> None:
        applied.append(intent)
        if intent is intents[1]:
            raise ValueError("boom")

    asyncio.run(drain_intents(pending, apply, lambda intent, reason: errors.append((intent, reason))))

    assert applied == intents, "an earlier failure must not drop later intents"
    assert len(errors) == 1
    assert errors[0][0] is intents[1]
    assert "ValueError: boom" in errors[0][1]


def test_point_rejects_an_unresolved_tag_string() -> None:
    # Previously returned the string as-is, which burnysc2 then choked on inside an outer
    # except; the intent looked submitted while nothing happened.
    with pytest.raises(ValueError):
        _point("1a2b3c")


def test_point_accepts_a_coordinate_pair_and_a_pointy_object() -> None:
    from_tuple = _point((12.0, 34.0))
    assert (round(from_tuple.x), round(from_tuple.y)) == (12, 34)

    class _Pointy:
        x = 5.4
        y = 6.4

    from_object = _point(_Pointy())
    assert (round(from_object.x), round(from_object.y)) == (5, 6)
