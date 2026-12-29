"""Game event source tests (ADR-0033).

The event source derives events by diffing consecutive GameStates. These tests pin each
rule, the sticky recency window, and the boundaries the ADR declares (no attribution, no
enemy-death detection, auto orders excluded).
"""

from __future__ import annotations

from game import GameState, PlayerState, Point2, UnitInstance
from runtime.event_source import (
    EVENT_ENEMY_ENTERED_VISION,
    EVENT_ENEMY_LOST,
    EVENT_ENGAGED,
    EVENT_ENGAGEMENT_STARTED,
    EVENT_ORDER_COMPLETED,
    EVENT_TOOK_DAMAGE,
    EVENT_UNIT_LOST,
    EventTracker,
)


def _driver_event(kind: str, payload: dict) -> dict:
    return {"kind": kind, "payload": payload}


def _order(ability: str) -> dict:
    return {"ability": ability, "target": None, "target_point": None, "target_tag": None}


def _unit(
    ref: str,
    *,
    owner: int = 0,
    pos: tuple[float, float] = (30.0, 30.0),
    hp: float = 45.0,
    orders: tuple[dict, ...] = (),
    type_ref: str = "terran/marine",
) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref=type_ref,
        owner=owner,
        pos=Point2(*pos),
        hp=hp,
        hp_max=45.0,
        orders=orders,
    )


def _state(units: tuple[UnitInstance, ...], seq: int, game_time: float | None = None) -> GameState:
    return GameState(
        seq=seq,
        game_time=float(seq) if game_time is None else game_time,
        tick=seq,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=1, supply_cap=15)},
        units=units,
        buildings=(),
        map_layers={},
    )


# ---- damage -----------------------------------------------------------------------


def test_hp_drop_is_took_damage() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", hp=45.0),), seq=1))
    snap = tracker.observe(_state((_unit("m1", hp=30.0),), seq=2))
    assert EVENT_TOOK_DAMAGE in snap.frame_events
    assert EVENT_TOOK_DAMAGE in snap.unit_events["m1"]


def test_no_damage_event_on_the_first_frame() -> None:
    """Nothing to diff against yet; a fresh unit must not look wounded."""
    tracker = EventTracker()
    snap = tracker.observe(_state((_unit("m1", hp=20.0),), seq=1))
    assert EVENT_TOOK_DAMAGE not in snap.frame_events


def test_healing_is_not_damage() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", hp=20.0),), seq=1))
    snap = tracker.observe(_state((_unit("m1", hp=45.0),), seq=2))
    assert EVENT_TOOK_DAMAGE not in snap.frame_events


def test_damage_is_sticky_for_the_recent_window_then_expires() -> None:
    tracker = EventTracker(recent_window=3.0)
    tracker.observe(_state((_unit("m1", hp=45.0),), seq=1, game_time=1.0))
    tracker.observe(_state((_unit("m1", hp=30.0),), seq=2, game_time=2.0))
    # Still "recently damaged" two seconds later, without any new hp loss.
    mid = tracker.observe(_state((_unit("m1", hp=30.0),), seq=3, game_time=4.0))
    assert EVENT_TOOK_DAMAGE in mid.unit_events.get("m1", frozenset())
    # Window (2.0 + 3.0) has passed.
    later = tracker.observe(_state((_unit("m1", hp=30.0),), seq=4, game_time=5.5))
    assert EVENT_TOOK_DAMAGE not in later.unit_events.get("m1", frozenset())


def test_damage_to_enemy_units_is_ignored() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1"), _unit("e1", owner=1, pos=(100.0, 100.0), hp=35.0)), seq=1))
    snap = tracker.observe(_state((_unit("m1"), _unit("e1", owner=1, pos=(100.0, 100.0), hp=5.0)), seq=2))
    assert EVENT_TOOK_DAMAGE not in snap.frame_events


# ---- deaths -----------------------------------------------------------------------


def test_own_unit_disappearing_is_unit_lost() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1"), _unit("m2")), seq=1))
    snap = tracker.observe(_state((_unit("m1"),), seq=2))
    assert EVENT_UNIT_LOST in snap.frame_events


def test_enemy_unit_disappearing_is_not_unit_lost() -> None:
    """Losing vision and dying are indistinguishable for enemies (ADR-0033 boundary)."""
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1"), _unit("e1", owner=1, pos=(100.0, 100.0))), seq=1))
    snap = tracker.observe(_state((_unit("m1"),), seq=2))
    assert EVENT_UNIT_LOST not in snap.frame_events


# ---- orders -----------------------------------------------------------------------


def test_order_disappearing_is_order_completed() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", orders=(_order("MOVE"),)),), seq=1))
    snap = tracker.observe(_state((_unit("m1"),), seq=2))
    assert EVENT_ORDER_COMPLETED in snap.frame_events


def test_mining_loop_does_not_raise_order_completed() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("w1", orders=(_order("HARVEST_GATHER"),), type_ref="terran/scv"),), seq=1))
    snap = tracker.observe(_state((_unit("w1", orders=(_order("HARVEST_RETURN"),), type_ref="terran/scv"),), seq=2))
    assert EVENT_ORDER_COMPLETED not in snap.frame_events
    snap2 = tracker.observe(_state((_unit("w1", type_ref="terran/scv"),), seq=3))
    assert EVENT_ORDER_COMPLETED not in snap2.frame_events


# ---- engagement -------------------------------------------------------------------


def test_nearby_hostile_makes_a_unit_engaged() -> None:
    tracker = EventTracker(engage_radius=10.0)
    snap = tracker.observe(_state((_unit("m1", pos=(30.0, 30.0)), _unit("e1", owner=1, pos=(35.0, 30.0))), seq=1))
    assert EVENT_ENGAGED in snap.unit_events["m1"]
    assert EVENT_ENGAGED in snap.frame_events


def test_distant_hostile_does_not_make_a_unit_engaged() -> None:
    tracker = EventTracker(engage_radius=10.0)
    snap = tracker.observe(_state((_unit("m1", pos=(30.0, 30.0)), _unit("e1", owner=1, pos=(90.0, 90.0))), seq=1))
    assert EVENT_ENGAGED not in snap.unit_events.get("m1", frozenset())


def test_attack_order_makes_a_unit_engaged_without_a_visible_enemy() -> None:
    tracker = EventTracker()
    snap = tracker.observe(_state((_unit("m1", orders=(_order("ATTACK"),)),), seq=1))
    assert EVENT_ENGAGED in snap.unit_events["m1"]


def test_neutral_units_never_count_as_hostile() -> None:
    tracker = EventTracker(engage_radius=10.0)
    geyser = _unit("g1", owner=-1, pos=(32.0, 30.0), type_ref="neutral/vespene_geyser")
    snap = tracker.observe(_state((_unit("m1", pos=(30.0, 30.0)), geyser), seq=1))
    assert EVENT_ENGAGED not in snap.unit_events.get("m1", frozenset())


def test_engagement_started_is_a_transition_not_a_state() -> None:
    tracker = EventTracker()
    peaceful = (_unit("m1", pos=(30.0, 30.0)),)
    contact = (_unit("m1", pos=(30.0, 30.0)), _unit("e1", owner=1, pos=(33.0, 30.0)))
    tracker.observe(_state(peaceful, seq=1))
    first = tracker.observe(_state(contact, seq=2))
    assert EVENT_ENGAGEMENT_STARTED in first.frame_events
    second = tracker.observe(_state(contact, seq=3))
    assert EVENT_ENGAGEMENT_STARTED not in second.frame_events, "still engaged, not newly engaged"
    assert EVENT_ENGAGED in second.frame_events


def test_engagement_started_not_raised_on_the_first_observed_frame() -> None:
    tracker = EventTracker()
    contact = (_unit("m1", pos=(30.0, 30.0)), _unit("e1", owner=1, pos=(33.0, 30.0)))
    snap = tracker.observe(_state(contact, seq=1))
    assert EVENT_ENGAGEMENT_STARTED not in snap.frame_events
    assert EVENT_ENGAGED in snap.frame_events


# ---- idempotence ------------------------------------------------------------------


def test_observing_the_same_seq_twice_does_not_double_count() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", hp=45.0),), seq=1))
    frame = _state((_unit("m1", hp=30.0),), seq=2)
    first = tracker.observe(frame)
    again = tracker.observe(frame)
    assert EVENT_TOOK_DAMAGE in first.frame_events
    assert again.frame_events == frozenset(), "a re-observed frame must not re-raise events"
    # The sticky view is still correct.
    assert EVENT_TOOK_DAMAGE in again.unit_events["m1"]


# ---- snapshot helpers -------------------------------------------------------------


def test_for_units_is_the_union_over_members() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", hp=45.0), _unit("m2", hp=45.0)), seq=1))
    snap = tracker.observe(
        _state((_unit("m1", hp=30.0), _unit("m2", hp=45.0), _unit("e1", owner=1, pos=(31.0, 30.0))), seq=2)
    )
    assert snap.has(["m1"], EVENT_TOOK_DAMAGE)
    assert not snap.has(["m2"], EVENT_TOOK_DAMAGE)
    assert EVENT_TOOK_DAMAGE in snap.for_units(["m1", "m2"])
    assert snap.for_units([]) == frozenset()


# ---- driver event stream (ADR-0035) ---------------------------------------------


def test_driver_damage_event_carries_the_attacker() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", hp=45.0),), seq=1))
    snap = tracker.observe(
        _state((_unit("m1", hp=45.0),), seq=2),  # no hp drop: the diff sees nothing
        driver_events=[
            _driver_event(
                "unit_took_damage",
                {
                    "unit_ref": "m1",
                    "owner": 0,
                    "type_ref": "terran/marine",
                    "amount": 7.0,
                    "attacker_type_ref": "zerg/zergling",
                },
            )
        ],
    )
    assert EVENT_TOOK_DAMAGE in snap.unit_events["m1"]
    assert snap.unit_damage_sources["m1"] == frozenset({"zerg/zergling"})
    assert snap.damaged_by(["m1"], "zerg/zergling") is True
    assert snap.damaged_by(["m1"], "terran/marine") is False


def test_driver_damage_without_an_attacker_still_reports_the_damage() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1", hp=45.0),), seq=1))
    snap = tracker.observe(
        _state((_unit("m1", hp=45.0),), seq=2),
        driver_events=[
            _driver_event(
                "unit_took_damage",
                {"unit_ref": "m1", "owner": 0, "type_ref": "terran/marine", "amount": 4.0, "attacker_type_ref": None},
            )
        ],
    )
    assert EVENT_TOOK_DAMAGE in snap.unit_events["m1"]
    assert snap.unit_damage_sources.get("m1", frozenset()) == frozenset(), (
        "no attribution must not be reported as 'nobody hit me'"
    )


def test_enemy_death_comes_only_from_the_driver_stream() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1"), _unit("e1", owner=1, pos=(100.0, 100.0))), seq=1))
    # Diff path alone: an enemy disappearing could be a death OR vision loss.
    diff_only = tracker.observe(_state((_unit("m1"),), seq=2))
    assert EVENT_ENEMY_LOST not in diff_only.frame_events
    # Driver path: the game itself said it died.
    tracker2 = EventTracker()
    tracker2.observe(_state((_unit("m1"), _unit("e1", owner=1, pos=(100.0, 100.0))), seq=1))
    with_death = tracker2.observe(
        _state((_unit("m1"),), seq=2),
        driver_events=[_driver_event("unit_died", {"unit_ref": "e1", "owner": 1, "type_ref": "zerg/zergling"})],
    )
    assert EVENT_ENEMY_LOST in with_death.frame_events


def test_enemy_entered_vision_is_a_driver_event() -> None:
    tracker = EventTracker()
    tracker.observe(_state((_unit("m1"),), seq=1))
    snap = tracker.observe(
        _state((_unit("m1"),), seq=2),
        driver_events=[_driver_event("enemy_entered_vision", {"unit_ref": "e9", "type_ref": "zerg/mutalisk"})],
    )
    assert EVENT_ENEMY_ENTERED_VISION in snap.frame_events


def test_attribution_expires_with_the_window() -> None:
    tracker = EventTracker(recent_window=3.0)
    tracker.observe(_state((_unit("m1", hp=45.0),), seq=1, game_time=1.0))
    snap = tracker.observe(
        _state((_unit("m1", hp=45.0),), seq=2, game_time=2.0),
        driver_events=[
            _driver_event(
                "unit_took_damage",
                {
                    "unit_ref": "m1",
                    "owner": 0,
                    "type_ref": "terran/marine",
                    "amount": 5.0,
                    "attacker_type_ref": "zerg/zergling",
                },
            )
        ],
    )
    assert snap.damaged_by(["m1"], "zerg/zergling") is True
    later = tracker.observe(_state((_unit("m1", hp=45.0),), seq=3, game_time=5.5))
    assert later.damaged_by(["m1"], "zerg/zergling") is False
