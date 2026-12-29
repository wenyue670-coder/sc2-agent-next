"""UserTakeoverDetector tests (ADR-0006); the detector moved from driver to runtime in A2."""

from __future__ import annotations

from game import Point2
from game.events import Intent
from runtime.user_takeover import UserTakeoverDetector


def test_expected_order_not_takeover() -> None:
    detector = UserTakeoverDetector()
    intent = Intent(kind="move", unit_refs=("u1",), target=Point2(1.0, 2.0))
    detector.register_intent(intent)
    assert detector.check_unit("u1", ["MOVE"]) is False


def test_auto_order_not_takeover() -> None:
    detector = UserTakeoverDetector()
    assert detector.check_unit("u2", ["HARVEST_GATHER"]) is False


def test_unexpected_order_is_takeover() -> None:
    detector = UserTakeoverDetector()
    assert detector.check_unit("u3", ["HOLDPOSITION"]) is True


def test_clear_resets_expected() -> None:
    detector = UserTakeoverDetector()
    detector.register_intent(Intent(kind="move", unit_refs=("u1",)))
    detector.clear()
    # After clear, HOLDPOSITION is not expected and not in the whitelist.
    assert detector.check_unit("u1", ["HOLDPOSITION"]) is True
