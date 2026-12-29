"""接管账本（006 P1-7 / ADR-0006 §7）。

玩家接管单位后要记住"它原本属于哪个组"，停手后送回去；单位死了必须立刻忘掉，
否则 ref 被复用时会把它送回错误的组。
"""

from __future__ import annotations

from game import GameState, PlayerState, Point2, UnitInstance
from runtime.takeover import TakeoverLedger


def _unit(ref: str, orders: tuple[dict[str, str], ...] = ()) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref="terran/marine",
        owner=0,
        pos=Point2(30.0, 30.0),
        hp=45.0,
        hp_max=45.0,
        orders=orders,
    )


def _state(units: tuple[UnitInstance, ...], game_time: float = 10.0) -> GameState:
    return GameState(
        seq=1,
        game_time=game_time,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=1, supply_cap=15)},
        units=units,
        buildings=(),
        map_layers={},
    )


class _Groups:
    """The two things the ledger needs from GroupManager."""

    def __init__(self, known: set[str], accept: bool = True) -> None:
        self.groups = {gid: object() for gid in known}
        self.accept = accept
        self.reengaged: list[tuple[str, str]] = []

    def reengage_user_unit(self, group_id: str, unit_ref: str) -> bool:
        if not self.accept:
            return False
        self.reengaged.append((group_id, unit_ref))
        return True


def test_note_remembers_origin_and_time() -> None:
    ledger = TakeoverLedger()
    ledger.note("u1", "g1", 12.5)
    assert ledger.origins() == {"u1": "g1"}
    assert ledger.taken_at() == {"u1": 12.5}
    assert len(ledger) == 1


def test_forget_drops_both_maps() -> None:
    ledger = TakeoverLedger()
    ledger.note("u1", "g1", 1.0)
    ledger.forget("u1")
    assert ledger.origins() == {}
    assert ledger.taken_at() == {}


def test_prune_drops_units_the_pool_no_longer_tracks() -> None:
    ledger = TakeoverLedger()
    ledger.note("dead", "g1", 1.0)
    ledger.note("alive", "g2", 1.0)
    ledger.prune({"alive"})
    assert ledger.origins() == {"alive": "g2"}


def test_maybe_reengage_returns_an_idle_unit_after_the_delay() -> None:
    ledger = TakeoverLedger()
    ledger.note("a1", "g1", 1.0)
    groups = _Groups({"g1"})
    ledger.maybe_reengage(_state((_unit("a1"),)), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0)
    assert groups.reengaged == [("g1", "a1")]
    assert ledger.origins() == {}, "送回之后账本要清掉"


def test_maybe_reengage_waits_for_the_delay() -> None:
    ledger = TakeoverLedger()
    ledger.note("a1", "g1", 9.0)
    groups = _Groups({"g1"})
    ledger.maybe_reengage(_state((_unit("a1"),)), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0)
    assert groups.reengaged == []
    assert ledger.origins() == {"a1": "g1"}


def test_maybe_reengage_forgets_a_group_that_no_longer_exists() -> None:
    ledger = TakeoverLedger()
    ledger.note("a1", "gone", 1.0)
    groups = _Groups(set())
    ledger.maybe_reengage(_state((_unit("a1"),)), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0)
    assert ledger.origins() == {}


def test_maybe_reengage_keeps_a_busy_unit() -> None:
    ledger = TakeoverLedger()
    ledger.note("a1", "g1", 1.0)
    groups = _Groups({"g1"})
    busy = _unit("a1", orders=({"ability": "MOVE"},))
    ledger.maybe_reengage(_state((busy,)), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0)
    assert groups.reengaged == []
    assert ledger.origins() == {"a1": "g1"}


def test_group_return_waits_after_a_long_player_move() -> None:
    ledger = TakeoverLedger()
    ledger.note("a1", "g1", 1.0)
    groups = _Groups({"g1"})
    busy = _unit("a1", orders=({"ability": "MOVE"},))
    for t in (2.0, 8.0, 20.0):
        ledger.maybe_reengage(_state((busy,), t), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0)
    for t in (20.1, 24.9):
        ledger.maybe_reengage(
            _state((_unit("a1"),), t), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0
        )
        assert groups.reengaged == [], "arrival must not spend the idle grace period"
    assert ledger.taken_at() == {"a1": 1.0}, "retain the original takeover identity"
    ledger.maybe_reengage(
        _state((_unit("a1"),), 25.1), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0
    )
    assert groups.reengaged == [("g1", "a1")]


def test_another_player_move_restarts_the_group_idle_grace() -> None:
    ledger = TakeoverLedger()
    ledger.note("a1", "g1", 1.0)
    groups = _Groups({"g1"})
    busy = _unit("a1", orders=({"ability": "MOVE"},))
    for t, unit in ((10.0, busy), (12.0, _unit("a1")), (14.0, busy), (14.2, _unit("a1")), (19.1, _unit("a1"))):
        ledger.maybe_reengage(_state((unit,), t), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0)
        assert groups.reengaged == []
    ledger.maybe_reengage(
        _state((_unit("a1"),), 19.2), user_leased_refs=["a1"], groups=groups, reengage_after_seconds=5.0
    )
    assert groups.reengaged == [("g1", "a1")]
