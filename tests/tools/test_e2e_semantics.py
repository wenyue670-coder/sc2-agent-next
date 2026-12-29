"""E2E semantic verifier tests (004 remediation, phase 2).

These are the negative validations the plan asked for, kept permanently instead of run
once by hand: a fabricated (0, 0) target, an out-of-area target, a target-less move, an
Intent with no units, and an order that never appears must each fail the verifier.  They
also pin the ability names burnysc2 reports (generic remap: MOVE_MOVE -> MOVE).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from tools.e2e_semantics import (
    INTENT_ABILITY,
    IntentVerifier,
    PlayableArea,
    playable_area_from_geometry,
)

AREA = PlayableArea(8.0, 8.0, 192.0, 192.0)


@dataclass
class FakeIntent:
    kind: str
    target: Any = None
    unit_refs: tuple[str, ...] = ("u1",)


@dataclass
class FakeUnit:
    unit_ref: str
    owner: int = 0
    orders: tuple[dict[str, Any], ...] = field(default_factory=tuple)


def _order(ability: str, x: float | None = None, y: float | None = None, tag: int | None = None) -> dict[str, Any]:
    point = None if x is None or y is None else {"x": x, "y": y}
    return {"ability": ability, "target": str(point), "target_point": point, "target_tag": tag}


def test_ability_names_match_the_generic_remap() -> None:
    assert INTENT_ABILITY["move"] == "MOVE"
    assert INTENT_ABILITY["attack"] == "ATTACK"
    assert INTENT_ABILITY["patrol"] == "PATROL"
    assert INTENT_ABILITY["hold_position"] == "HOLDPOSITION"


def test_playable_area_parsing() -> None:
    geometry = {"playable_area": {"tl": {"x": 8, "y": 8}, "br": {"x": 192, "y": 192}}}
    assert playable_area_from_geometry(geometry) == AREA
    assert playable_area_from_geometry(None) is None
    assert playable_area_from_geometry({}) is None


def test_origin_target_is_a_violation() -> None:
    """The exact bug this phase exists for: (0, 0) looks like success in SC2."""
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("attack", target={"x": 0.0, "y": 0.0})], frame=1)
    assert not verifier.ok
    assert "origin" in verifier.failure_report()


def test_missing_target_is_a_violation_for_targeted_kinds() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("move", target=None)], frame=1)
    assert not verifier.ok
    assert "missing" in verifier.failure_report()


def test_target_outside_the_playable_area_is_a_violation() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("move", target={"x": 500.0, "y": 500.0})], frame=1)
    assert not verifier.ok
    assert "outside" in verifier.failure_report()


def test_intent_without_units_is_a_violation() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("attack", target={"x": 100.0, "y": 100.0}, unit_refs=())], frame=1)
    assert not verifier.ok
    assert "no unit_refs" in verifier.failure_report()


def test_matching_order_on_our_unit_satisfies_the_intent() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("attack", target={"x": 100.0, "y": 100.0})], frame=1)
    verifier.observe([FakeUnit("u1", owner=0, orders=(_order("ATTACK", 100.5, 99.8),))], frame=2)
    verifier.finish()
    assert verifier.ok, verifier.failure_report()
    assert verifier.matched == 1


def test_order_from_an_enemy_unit_does_not_count() -> None:
    """The old smoke test scanned every unit, so an enemy attack-move made it green."""
    verifier = IntentVerifier(area=AREA, window_frames=2)
    verifier.record([FakeIntent("attack", target={"x": 100.0, "y": 100.0})], frame=1)
    verifier.observe([FakeUnit("u1", owner=1, orders=(_order("ATTACK", 100.0, 100.0),))], frame=2)
    verifier.observe([FakeUnit("u1", owner=1, orders=(_order("ATTACK", 100.0, 100.0),))], frame=3)
    assert not verifier.ok
    assert "no matching ATTACK order" in verifier.failure_report()


def test_order_for_a_different_unit_does_not_count() -> None:
    verifier = IntentVerifier(area=AREA, window_frames=1)
    verifier.record([FakeIntent("move", target={"x": 50.0, "y": 50.0}, unit_refs=("u1",))], frame=1)
    verifier.observe([FakeUnit("u2", owner=0, orders=(_order("MOVE", 50.0, 50.0),))], frame=2)
    assert not verifier.ok


def test_order_aimed_somewhere_else_does_not_count() -> None:
    verifier = IntentVerifier(area=AREA, tolerance=2.0, window_frames=1)
    verifier.record([FakeIntent("move", target={"x": 50.0, "y": 50.0})], frame=1)
    verifier.observe([FakeUnit("u1", owner=0, orders=(_order("MOVE", 90.0, 90.0),))], frame=2)
    assert not verifier.ok
    assert verifier.matched == 0


def test_snapping_within_tolerance_still_counts() -> None:
    verifier = IntentVerifier(area=AREA, tolerance=2.0)
    verifier.record([FakeIntent("move", target={"x": 50.0, "y": 50.0})], frame=1)
    verifier.observe([FakeUnit("u1", owner=0, orders=(_order("MOVE", 51.4, 50.9),))], frame=2)
    verifier.finish()
    assert verifier.ok and verifier.matched == 1


def test_unit_targeted_attack_order_satisfies_an_attack_intent() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("attack", target={"x": 100.0, "y": 100.0})], frame=1)
    verifier.observe([FakeUnit("u1", owner=0, orders=(_order("ATTACK", tag=4321),))], frame=2)
    verifier.finish()
    assert verifier.ok and verifier.matched == 1


def test_target_less_kinds_are_not_required_to_carry_a_target() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("hold_position", target=None)], frame=1)
    verifier.observe([FakeUnit("u1", owner=0, orders=(_order("HOLDPOSITION"),))], frame=2)
    verifier.finish()
    assert verifier.ok and verifier.matched == 1


def test_intent_that_never_produced_an_order_fails_at_game_end() -> None:
    verifier = IntentVerifier(area=AREA)
    verifier.record([FakeIntent("move", target={"x": 50.0, "y": 50.0})], frame=1)
    verifier.observe([FakeUnit("u1", owner=0, orders=())], frame=2)
    verifier.finish()
    assert not verifier.ok
    assert "before the game ended" in verifier.failure_report()
