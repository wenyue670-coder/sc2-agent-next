"""Game event source: derive events by diffing consecutive GameStates (ADR-0033).

Our own units are always fully visible, so "took damage", "died" and "order finished" are
all observable from two consecutive snapshots - no game callbacks needed, and the result is
deterministic and testable offline.

Two scopes, deliberately separate:

- **unit level** (``EventSnapshot.unit_events``): ``engaged`` / ``under_attack`` answer per
  group slot, by taking the union over that slot's current members.
- **strategy level** (``EventSnapshot.frame_events`` accumulated by the executor):
  ``event_occurred`` / ``user_cancel`` ask "did this happen during this Strategy's life".

``took_damage`` and ``engaged`` are "recent" facts and carry a sticky window
(``recent_window``), because a single-frame instantaneous value is nearly impossible to
branch on.  ``unit_lost`` / ``order_completed`` / ``engagement_started`` are transitions and
only appear in the frame they happen.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from game.state import GameState, UnitInstance

__all__ = [
    "DEFAULT_ENGAGE_RADIUS",
    "DEFAULT_RECENT_WINDOW",
    "EVENT_ENGAGED",
    "EVENT_ENGAGEMENT_STARTED",
    "EVENT_ORDER_COMPLETED",
    "EVENT_TOOK_DAMAGE",
    "EVENT_UNIT_LOST",
    "EVENT_UNIT_TAKEN_OVER",
    "EVENT_USER_CANCEL",
    "EventSnapshot",
    "EventTracker",
]

EVENT_TOOK_DAMAGE = "took_damage"
EVENT_UNIT_LOST = "unit_lost"
EVENT_ORDER_COMPLETED = "order_completed"
EVENT_ENGAGED = "engaged"
EVENT_ENGAGEMENT_STARTED = "engagement_started"
# Driver-only events (ADR-0035): the state diff cannot distinguish an enemy dying from an
# enemy leaving vision, so these come exclusively from burnysc2 callbacks.
EVENT_ENEMY_LOST = "enemy_lost"
EVENT_ENEMY_ENTERED_VISION = "enemy_entered_vision"
# Runtime notifications: handing off units does not cancel their entire strategy.
EVENT_UNIT_TAKEN_OVER = "unit_taken_over"
EVENT_USER_CANCEL = "user_cancel"

DEFAULT_ENGAGE_RADIUS = 10.0
DEFAULT_RECENT_WINDOW = 3.0

# Orders the game issues on its own; a mining loop must not look like "order completed".
AUTO_ORDER_ABILITIES = frozenset(
    {
        "HARVEST_GATHER",
        "HARVEST_RETURN",
        "HARVEST_MOVE",
        "BUILD",
        "REPAIR",
    }
)

ATTACK_ORDER_ABILITIES = frozenset({"ATTACK", "ATTACK_ATTACK", "SCAN_MOVE"})


@dataclass(frozen=True, slots=True)
class EventSnapshot:
    """Events visible for one frame."""

    seq: int
    game_time: float
    unit_events: Mapping[str, frozenset[str]]
    frame_events: frozenset[str]
    # unit_ref -> attacker type_refs within the recent window (ADR-0035 attribution).
    unit_damage_sources: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def for_units(self, unit_refs: Iterable[str]) -> frozenset[str]:
        """Union of events over the given units (how slot-scoped atoms answer)."""
        names: set[str] = set()
        for ref in unit_refs:
            names |= self.unit_events.get(ref, frozenset())
        return frozenset(names)

    def has(self, unit_refs: Iterable[str], name: str) -> bool:
        return any(name in self.unit_events.get(ref, frozenset()) for ref in unit_refs)

    def damaged_by(self, unit_refs: Iterable[str], type_ref: str) -> bool:
        """Whether any of these units was recently hit by the given attacker type."""
        return any(type_ref in self.unit_damage_sources.get(ref, frozenset()) for ref in unit_refs)


def _distance(a: Any, b: Any) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


def _is_own(unit: UnitInstance) -> bool:
    return unit.owner == 0


def _is_hostile(unit: UnitInstance) -> bool:
    # owner 0 is us, -1 is neutral (geysers pushed by the driver).
    return unit.owner not in (0, -1)


def _meaningful_orders(unit: UnitInstance) -> frozenset[str]:
    return frozenset(
        str(order.get("ability", ""))
        for order in unit.orders
        if str(order.get("ability", "")) not in AUTO_ORDER_ABILITIES and order.get("ability")
    )


@dataclass(slots=True)
class EventTracker:
    """Stateful per-game tracker; call :meth:`observe` once per frame, in order."""

    engage_radius: float = DEFAULT_ENGAGE_RADIUS
    recent_window: float = DEFAULT_RECENT_WINDOW
    _last_hp: dict[str, float] = field(default_factory=dict)
    _last_orders: dict[str, frozenset[str]] = field(default_factory=dict)
    _last_engaged: set[str] = field(default_factory=set)
    _damaged_until: dict[str, float] = field(default_factory=dict)
    _engaged_until: dict[str, float] = field(default_factory=dict)
    _damage_sources_until: dict[str, dict[str, float]] = field(default_factory=dict)
    _last_seq: int | None = None

    def observe(self, state: GameState, driver_events: Any = None) -> EventSnapshot:
        """Diff this frame against the previous one and return the visible events.

        ``driver_events`` is an optional sequence of game.events.GameEvent (ADR-0035) which
        fills the diff's blind spots: enemy deaths, exact damage amounts and attacker
        attribution. Re-observing the same ``seq`` returns the same answer without advancing
        state, so a caller that processes a frame twice cannot double-count events.
        """
        now = state.game_time
        own = [u for u in state.units if _is_own(u)]
        hostiles = [u.pos for u in state.units if _is_hostile(u)]

        if self._last_seq is not None and state.seq == self._last_seq:
            return self._snapshot(state, frozenset())

        first_frame = self._last_seq is None
        frame_events: set[str] = set()
        engaged_now: set[str] = set()

        # --- driver events (ADR-0035): exact amounts, enemy deaths, attribution ---------
        for event in list(driver_events or ()):
            if isinstance(event, dict):
                kind = str(event.get("kind", ""))
                payload = dict(event.get("payload") or {})
            else:
                kind = str(getattr(event, "kind", ""))
                payload = dict(getattr(event, "payload", {}) or {})
            unit_ref = str(payload.get("unit_ref", ""))
            if kind == "unit_took_damage" and unit_ref:
                # Precise amount: callbacks can fire several times between frames, so this
                # replaces the hp diff as the damage source when available.
                self._damaged_until[unit_ref] = now + self.recent_window
                frame_events.add(EVENT_TOOK_DAMAGE)
                attacker = payload.get("attacker_type_ref")
                if attacker:
                    self._damage_sources_until.setdefault(unit_ref, {})[str(attacker)] = now + self.recent_window
            elif kind == "unit_died":
                if int(payload.get("owner", 0)) == 0:
                    frame_events.add(EVENT_UNIT_LOST)
                else:
                    frame_events.add(EVENT_ENEMY_LOST)
            elif kind == "enemy_entered_vision":
                frame_events.add(EVENT_ENEMY_ENTERED_VISION)

        # --- damage -----------------------------------------------------------------
        # The hp diff remains the fallback: without driver events it is the only signal.
        for unit in own:
            previous = self._last_hp.get(unit.unit_ref)
            if previous is not None and unit.hp < previous and self._damaged_until.get(unit.unit_ref, 0.0) < now:
                self._damaged_until[unit.unit_ref] = now + self.recent_window
                frame_events.add(EVENT_TOOK_DAMAGE)

        # --- deaths -----------------------------------------------------------------
        current_refs = {u.unit_ref for u in own}
        for ref in self._last_hp:
            if ref not in current_refs:
                # Own units cannot vanish by losing vision, so gone == lost.
                frame_events.add(EVENT_UNIT_LOST)
                break

        # --- order completion --------------------------------------------------------
        orders_now: dict[str, frozenset[str]] = {u.unit_ref: _meaningful_orders(u) for u in own}
        for ref, previous_orders in self._last_orders.items():
            if previous_orders and ref in orders_now and not orders_now[ref]:
                frame_events.add(EVENT_ORDER_COMPLETED)
                break

        # --- engagement --------------------------------------------------------------
        for unit in own:
            attacking = bool(orders_now.get(unit.unit_ref, frozenset()) & ATTACK_ORDER_ABILITIES)
            recently_damaged = self._damaged_until.get(unit.unit_ref, 0.0) >= now
            near_hostile = any(_distance(unit.pos, pos) <= self.engage_radius for pos in hostiles)
            if attacking or recently_damaged or near_hostile:
                engaged_now.add(unit.unit_ref)
                self._engaged_until[unit.unit_ref] = now + self.recent_window
                if not first_frame and unit.unit_ref not in self._last_engaged:
                    frame_events.add(EVENT_ENGAGEMENT_STARTED)
        if engaged_now:
            frame_events.add(EVENT_ENGAGED)

        # --- advance -----------------------------------------------------------------
        self._last_hp = {u.unit_ref: u.hp for u in own}
        self._last_orders = orders_now
        self._last_engaged = engaged_now
        self._last_seq = state.seq
        self._prune(now)
        return self._snapshot(state, frozenset(frame_events))

    def _prune(self, now: float) -> None:
        for store in (self._damaged_until, self._engaged_until):
            for ref in [ref for ref, deadline in store.items() if deadline < now]:
                del store[ref]
        for ref in [ref for ref in self._damage_sources_until if ref not in self._damaged_until]:
            del self._damage_sources_until[ref]
        for ref, sources in list(self._damage_sources_until.items()):
            for attacker in [a for a, deadline in sources.items() if deadline < now]:
                del sources[attacker]
            if not sources:
                del self._damage_sources_until[ref]

    def _snapshot(self, state: GameState, frame_events: frozenset[str]) -> EventSnapshot:
        now = state.game_time
        unit_events: dict[str, frozenset[str]] = {}
        for ref, deadline in self._damaged_until.items():
            if deadline >= now:
                unit_events[ref] = unit_events.get(ref, frozenset()) | {EVENT_TOOK_DAMAGE}
        for ref, deadline in self._engaged_until.items():
            if deadline >= now:
                unit_events[ref] = unit_events.get(ref, frozenset()) | {EVENT_ENGAGED}
        damage_sources: dict[str, frozenset[str]] = {}
        for ref, sources in self._damage_sources_until.items():
            active = frozenset(attacker for attacker, deadline in sources.items() if deadline >= now)
            if active:
                damage_sources[ref] = active
        return EventSnapshot(
            seq=state.seq,
            game_time=now,
            unit_events=unit_events,
            frame_events=frame_events,
            unit_damage_sources=damage_sources,
        )
