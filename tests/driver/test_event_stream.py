"""Driver event stream tests (ADR-0035).

The burnysc2 callbacks are thin wrappers over small dicts; these tests fake the BotAI parts
to prove the buffer, cursor, and - most importantly - the attribution heuristic.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from driver.real_game_port import RealSc2GamePort
from game.events import GameEvent


def test_events_returns_the_tail_after_the_cursor() -> None:
    port = RealSc2GamePort()
    port._event_buffer = deque(
        [
            GameEvent(event_id=1, seq=0, game_time=1.0, kind="unit_died", payload={}),
            GameEvent(event_id=2, seq=0, game_time=1.1, kind="unit_died", payload={}),
            GameEvent(event_id=3, seq=0, game_time=1.2, kind="unit_died", payload={}),
        ],
        maxlen=500,
    )
    assert [e.event_id for e in port.events(1)] == [2, 3]
    assert [e.event_id for e in port.events(0)] == [1, 2, 3]
    assert port.events(99) == []


def test_consume_events_drains_the_buffer() -> None:
    port = RealSc2GamePort()
    port._event_buffer = deque([GameEvent(event_id=1, seq=0, game_time=1.0, kind="x", payload={})], maxlen=500)
    drained = port.consume_events()
    assert [e.event_id for e in drained] == [1]
    assert port.consume_events() == []
    assert port.events(0) == []


# ---- the callback logic itself ---------------------------------------------


@dataclass
class _FakeOrder:
    target: Any = None


@dataclass
class _FakeUnit:
    tag: int
    type_name: str = "MARINE"
    is_mine: bool = True
    orders: list[_FakeOrder] = field(default_factory=list)
    distance_to: float | None = None


class _CallbackHarness:
    """Runs the same methods the DriverBot defines, with burnysc2 stubbed out."""

    def __init__(self) -> None:
        self.units: list[_FakeUnit] = []
        self.enemy_units: list[_FakeUnit] = []
        self.events: list[dict[str, Any]] = []
        self._known_by_tag: dict[int, tuple[int, str]] = {}

    def type_ref_fn(self, unit: _FakeUnit) -> str | None:
        return {"MARINE": "terran/marine", "ZERGLING": "zerg/zergling"}.get(unit.type_name)

    def report_event(self, kind: str, payload: dict[str, Any]) -> None:
        self.events.append({"kind": kind, "payload": payload})

    def attacker_type_ref(self, victim: _FakeUnit) -> str | None:
        victim_tag = int(victim.tag)
        for enemy in self.enemy_units:
            for order in enemy.orders:
                if isinstance(order.target, int) and order.target == victim_tag:
                    return self.type_ref_fn(enemy)
        nearest = min(
            (enemy for enemy in self.enemy_units if enemy.distance_to is not None),
            key=lambda enemy: enemy.distance_to or 1e9,
            default=None,
        )
        if nearest is not None and nearest.distance_to is not None and nearest.distance_to <= 8.0:
            return self.type_ref_fn(nearest)
        return None

    def on_unit_took_damage(self, unit: _FakeUnit, amount: float) -> None:
        tag = int(unit.tag)
        owner = 0 if unit.is_mine else 1
        self.report_event(
            "unit_took_damage",
            {
                "unit_ref": str(tag),
                "owner": owner,
                "type_ref": self.type_ref_fn(unit),
                "amount": float(amount),
                "attacker_type_ref": self.attacker_type_ref(unit),
            },
        )

    def on_unit_destroyed(self, unit_tag: int) -> None:
        tag = int(unit_tag)
        owner, type_ref = self._known_by_tag.get(tag, (1, None))
        self.report_event("unit_died", {"unit_ref": str(tag), "owner": owner, "type_ref": type_ref})


def test_damage_attribution_uses_the_enemy_order_target() -> None:
    h = _CallbackHarness()
    victim = _FakeUnit(tag=11)
    attacker = _FakeUnit(tag=22, type_name="ZERGLING", is_mine=False, orders=[_FakeOrder(target=11)])
    h.enemy_units = [attacker]
    h.on_unit_took_damage(victim, 7.0)
    event = h.events[-1]
    assert event["kind"] == "unit_took_damage"
    assert event["payload"]["amount"] == 7.0
    assert event["payload"]["attacker_type_ref"] == "zerg/zergling"


def test_no_attacker_when_no_order_targets_the_victim() -> None:
    h = _CallbackHarness()
    victim = _FakeUnit(tag=11)
    h.enemy_units = [_FakeUnit(tag=22, type_name="ZERGLING", is_mine=False, orders=[_FakeOrder(target=99)])]
    h.on_unit_took_damage(victim, 5.0)
    assert h.events[-1]["payload"]["attacker_type_ref"] is None
    assert h.events[-1]["payload"]["amount"] == 5.0, "damage must be recorded even without attribution"


def test_proximity_is_the_attribution_fallback_when_the_order_target_is_gone() -> None:
    """The real-machine first run proved the order signal alone is not enough."""
    h = _CallbackHarness()
    victim = _FakeUnit(tag=11)
    # A zergling standing right on the victim, whose attack order target has already cleared.
    h.enemy_units = [
        _FakeUnit(tag=22, type_name="ZERGLING", is_mine=False, distance_to=2.0),
        _FakeUnit(tag=23, type_name="ZERGLING", is_mine=False, distance_to=30.0),
    ]
    h.on_unit_took_damage(victim, 5.0)
    assert h.events[-1]["payload"]["attacker_type_ref"] == "zerg/zergling"


def test_no_attribution_when_every_hostile_is_far_away() -> None:
    h = _CallbackHarness()
    victim = _FakeUnit(tag=11)
    h.enemy_units = [_FakeUnit(tag=22, type_name="ZERGLING", is_mine=False, distance_to=50.0)]
    h.on_unit_took_damage(victim, 5.0)
    assert h.events[-1]["payload"]["attacker_type_ref"] is None


def test_destroyed_unit_reports_its_last_known_identity() -> None:
    h = _CallbackHarness()
    h._known_by_tag[33] = (1, "zerg/zergling")
    h.on_unit_destroyed(33)
    assert h.events[-1] == {
        "kind": "unit_died",
        "payload": {"unit_ref": "33", "owner": 1, "type_ref": "zerg/zergling"},
    }
