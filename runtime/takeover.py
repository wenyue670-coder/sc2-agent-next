"""User-takeover bookkeeping (ADR-0006 §7): who grabbed a unit, from where, and when to give it back.

Extracted from LivePipeline because that file sits at its size budget; it is a self-contained
ledger with its own invariants — a ref must be forgotten as soon as the unit dies (006 P1-7),
otherwise a reused ref would re-engage the wrong group.

B6 additions:
- units taken from the FREE pool (not from a group) are tracked too; they used to stay in
  ``user_leased`` forever because only group members had an origin;
- a player-built SCV is not yanked back mid-construction (BUILD/REPAIR are user orders now,
  see ``runtime.orders.has_user_order``);
- ``apply_takeovers`` centralizes the frame-level detection bookkeeping so the pipeline only
  wires the ports.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from game.state import GameState
from runtime.orders import is_unit_idle

FREE_REENGAGE_AFTER_SECONDS = 8.0


class ReengagePort(Protocol):
    """The slice of GroupManager this ledger needs: which groups exist, and how to return one.

    A protocol instead of the concrete manager keeps the ledger testable and keeps runtime
    packages from depending on each other's internals (ADR-0025).
    """

    @property
    def groups(self) -> Mapping[str, Any]: ...

    def reengage_user_unit(self, group_id: str, unit_ref: str) -> bool: ...


@dataclass(slots=True)
class TakeoverLedger:
    """Remembers which group a player-taken unit came from, and when it was taken."""

    _origin: dict[str, str] = field(default_factory=dict)
    _since: dict[str, float] = field(default_factory=dict)
    _free_since: dict[str, float] = field(default_factory=dict)
    _idle_since: dict[str, float] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self._origin) + len(self._free_since)

    def note(self, unit_ref: str, group_id: str, game_time: float) -> None:
        """Record that the player just took this unit away from this group."""
        self._origin[unit_ref] = group_id
        self._since[unit_ref] = game_time
        self._idle_since[unit_ref] = game_time
        self._free_since.pop(unit_ref, None)

    def note_free(self, unit_ref: str, game_time: float) -> None:
        """Record a unit taken from the free pool (no group to return to)."""
        self._free_since[unit_ref] = game_time

    def forget(self, unit_ref: str) -> None:
        self._origin.pop(unit_ref, None)
        self._since.pop(unit_ref, None)
        self._idle_since.pop(unit_ref, None)
        self._free_since.pop(unit_ref, None)

    def origins(self) -> dict[str, str]:
        """A copy, for tests and diagnostics."""
        return dict(self._origin)

    def taken_at(self) -> dict[str, float]:
        """A copy, for tests and diagnostics."""
        return dict(self._since)

    def free_taken_at(self) -> dict[str, float]:
        """A copy, for tests and diagnostics."""
        return dict(self._free_since)

    def prune(self, live_refs: set[str]) -> None:
        """Forget bookkeeping for units the pool no longer tracks (006 P1-7)."""
        for ref in [ref for ref in self._origin if ref not in live_refs]:
            self.forget(ref)
        for ref in [ref for ref in self._free_since if ref not in live_refs]:
            self.forget(ref)

    def maybe_reengage(
        self,
        enriched: GameState,
        *,
        user_leased_refs: Iterable[str],
        groups: ReengagePort,
        reengage_after_seconds: float,
        pool: Any = None,
        free_after_seconds: float = FREE_REENGAGE_AFTER_SECONDS,
    ) -> None:
        """Return user-taken units once the player stops.

        Group members go back to their original group; free-pool units (no origin) are
        handed back to the free pool after their own delay.  A unit still executing a user
        order (including BUILD/REPAIR) keeps waiting. Group idle grace starts
        when an idle frame is observed after that order, not when the move began.
        """
        for ref in list(user_leased_refs):
            origin = self._origin.get(ref)
            since = self._since.get(ref)
            if origin is None or since is None:
                continue
            unit = next((u for u in enriched.units if u.unit_ref == ref), None)
            if unit is None:
                continue
            if not is_unit_idle(unit):
                self._idle_since.pop(ref, None)
                continue
            idle_since = self._idle_since.setdefault(ref, enriched.game_time)
            if enriched.game_time - idle_since < reengage_after_seconds:
                continue
            if origin not in groups.groups:
                self.forget(ref)
                continue
            if groups.reengage_user_unit(origin, ref):
                self.forget(ref)

        if pool is None:
            return
        for ref in list(pool.user_leased):
            if ref in self._origin:
                continue
            unit = next((u for u in enriched.units if u.unit_ref == ref), None)
            since = self._free_since.setdefault(ref, enriched.game_time)
            if unit is not None and not is_unit_idle(unit):
                # Player is still using it: restart the idle timer.
                self._free_since[ref] = enriched.game_time
                continue
            if enriched.game_time - since < free_after_seconds:
                continue
            if pool.return_user_to_free(ref) is not None:
                self.forget(ref)


def apply_takeovers(
    *,
    units: Iterable[Any],
    detector: Any,
    groups: Any,
    pool: Any,
    ledger: TakeoverLedger,
    game_time: float,
    on_group_taken: Callable[[str], None] | None = None,
    enemy_buildings: Iterable[Any] = (),
) -> list[str]:
    """Detect player-issued orders, move units to the user lease, and update the ledger.

    Returns the refs detected this frame (useful for tests/diagnostics).  The pipeline used
    to inline this loop; keeping it here means the frame code only wires the ports and the
    bookkeeping is testable without a LivePipeline.
    """
    current = list(units)
    buildings = list(enemy_buildings)
    hostile = [(u.unit_ref, u.pos) for u in current if u.owner not in (0, -1)]
    hostile += [
        (b.building_ref, b.placement.center)
        for b in buildings
        if b.owner not in (0, -1) and b.placement.center is not None
    ]
    non_hostile = [u.unit_ref for u in current if u.owner in (0, -1)]
    non_hostile += [b.building_ref for b in buildings if b.owner in (0, -1)]
    hostile = detector.observe_hostiles(hostile, game_time, non_hostile_refs=non_hostile)
    recent_refs = detector.recent_hostile_refs(game_time)
    taken: list[str] = []
    for unit in current:
        close = [(ref, pos) for ref, pos in hostile if unit.pos.distance(pos) <= 12]
        known_hostiles = detector.known_hostile_refs()
        if not detector.check_unit(
            unit.unit_ref,
            unit.orders,
            game_time,
            position=unit.pos,
            available_reserve=unit.unit_ref in pool.free and unit.type_ref in {"terran/marine", "terran/marauder"},
            auto_attack_targets=known_hostiles,
            auto_attack_points=tuple(pos for ref, pos in close if ref in recent_refs),
        ):
            continue
        for group_id, group in list(groups.groups.items()):
            if unit.unit_ref not in group.leased_units:
                continue
            ledger.note(unit.unit_ref, group_id, game_time)
            groups.user_takeover(group_id, unit.unit_ref)
            bound = group.bound_strategy_instance_id
            if bound is not None and on_group_taken is not None:
                on_group_taken(bound)
        if unit.unit_ref in pool.free:
            pool.user_takeover(unit.unit_ref)
            ledger.note_free(unit.unit_ref, game_time)
        taken.append(unit.unit_ref)
    return taken
