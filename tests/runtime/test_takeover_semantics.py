"""B6: takeover detection by (ability, target) signature, and returning user-taken units.

The old fingerprint was "every ability this unit ever received from flow", so once flow sent
MOVE the player's MOVE was invisible.  A naive "consume the expectation" design is also
wrong: SC2 MOVE orders persist for many frames, so frame 2 would flag our own order as a
takeover.  These tests pin the signature + keep-alive + TTL behaviour and the free-pool
return path.
"""

from __future__ import annotations

from game import GameState, PlayerState, Point2, UnitInstance
from game.events import Intent
from runtime.group_manager import GroupManager
from runtime.orders import has_user_order, is_unit_idle
from runtime.takeover import TakeoverLedger, apply_takeovers
from runtime.unit_pool import UnitPool
from runtime.user_takeover import UserTakeoverDetector

_DEFAULT_TARGET = Point2(10.0, 10.0)


def _intent(
    kind: str = "move",
    target: Point2 | str | None = _DEFAULT_TARGET,
    refs: tuple[str, ...] = ("u1",),
) -> Intent:
    return Intent(kind=kind, target=target, unit_refs=refs, reason="flow")


def _order(ability: str, point: tuple[float, float] | None = None) -> dict[str, object]:
    order: dict[str, object] = {"ability": ability, "target": None, "target_point": None, "target_tag": None}
    if point is not None:
        order["target_point"] = {"x": point[0], "y": point[1]}
    return order


def _unit(ref: str, orders: tuple[dict[str, object], ...] = ()) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref="terran/scv",
        owner=0,
        pos=Point2(30.0, 30.0),
        hp=45.0,
        hp_max=45.0,
        orders=orders,
    )


def _state(units: tuple[UnitInstance, ...], game_time: float) -> GameState:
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
    def __init__(self, known: set[str]) -> None:
        self.groups = {gid: object() for gid in known}
        self.reengaged: list[tuple[str, str]] = []

    def reengage_user_unit(self, group_id: str, unit_ref: str) -> bool:
        self.reengaged.append((group_id, unit_ref))
        return True


def test_our_persistent_move_order_is_never_flagged() -> None:
    detector = UserTakeoverDetector()
    detector.register_intent(_intent())
    order = _order("MOVE", (10.0, 10.0))
    for game_time in (0.0, 1.0, 9.0, 18.0, 40.0):  # spans well beyond the expectation TTL
        assert detector.check_unit("u1", [order], game_time=game_time) is False


def test_player_move_to_a_different_point_is_a_takeover() -> None:
    detector = UserTakeoverDetector()
    detector.register_intent(_intent())
    assert detector.check_unit("u1", [_order("MOVE", (40.0, 40.0))], game_time=1.0) is True


def test_same_target_within_snap_tolerance_is_ours() -> None:
    detector = UserTakeoverDetector()
    detector.register_intent(_intent())
    assert detector.check_unit("u1", [_order("MOVE", (11.5, 10.5))], game_time=1.0) is False


def test_player_stop_after_our_move_is_a_takeover() -> None:
    detector = UserTakeoverDetector()
    detector.register_intent(_intent())
    assert detector.check_unit("u1", [_order("STOP")], game_time=1.0) is True


def test_order_list_order_does_not_matter() -> None:
    detector = UserTakeoverDetector()
    detector.register_intent(_intent())
    ours = _order("MOVE", (10.0, 10.0))
    harvest = _order("HARVEST_GATHER")
    assert detector.check_unit("u1", [harvest, ours], game_time=1.0) is False
    assert detector.check_unit("u1", [ours, _order("HOLDPOSITION")], game_time=1.0) is True


def test_unobserved_expectation_expires_and_stops_masking_player_orders() -> None:
    detector = UserTakeoverDetector(ttl_seconds=10.0)
    detector.register_intent(_intent())
    # First frame creates the TTL anchor but the unit never showed our order.
    assert detector.check_unit("u1", [], game_time=0.0) is False
    # 15s later a player order to the same target must no longer be attributed to flow.
    assert detector.check_unit("u1", [_order("MOVE", (10.0, 10.0))], game_time=15.0) is True


def test_build_is_a_user_order_not_idle() -> None:
    building = _unit("w1", (_order("BUILD"),))
    assert has_user_order(building) is True
    assert is_unit_idle(building) is False
    harvesting = _unit("w2", (_order("HARVEST_GATHER"),))
    assert has_user_order(harvesting) is False
    assert is_unit_idle(harvesting) is True


def test_free_unit_is_returned_after_the_delay() -> None:
    pool = UnitPool()
    pool.sync_from_state([_unit("f1")])
    assert pool.user_takeover("f1") is True
    ledger = TakeoverLedger()
    ledger.note_free("f1", 0.0)
    ledger.maybe_reengage(
        _state((_unit("f1"),), game_time=9.0),
        user_leased_refs=pool.user_leased,
        groups=_Groups(set()),
        reengage_after_seconds=5.0,
        pool=pool,
    )
    assert "f1" in pool.free
    assert "f1" not in pool.user_leased
    assert ledger.free_taken_at() == {}


def test_busy_free_unit_keeps_waiting_and_restarts_its_timer() -> None:
    pool = UnitPool()
    busy = _unit("f1", (_order("MOVE", (50.0, 50.0)),))
    pool.sync_from_state([busy])
    pool.user_takeover("f1")
    ledger = TakeoverLedger()
    ledger.note_free("f1", 0.0)
    ledger.maybe_reengage(
        _state((busy,), game_time=20.0),
        user_leased_refs=pool.user_leased,
        groups=_Groups(set()),
        reengage_after_seconds=5.0,
        pool=pool,
    )
    assert "f1" not in pool.free
    assert ledger.free_taken_at()["f1"] == 20.0


def test_apply_takeovers_moves_a_leased_unit_and_signals_its_strategy() -> None:
    pool = UnitPool()
    unit = _unit("a1", (_order("HOLDPOSITION"),))
    pool.sync_from_state([unit])
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/scv": {"min": 1, "target": 1, "max": 1}}, [unit])
    groups.attach_strategy("G1", "s1")
    ledger = TakeoverLedger()
    signalled: list[str] = []

    taken = apply_takeovers(
        units=(unit,),
        detector=UserTakeoverDetector(),
        groups=groups,
        pool=pool,
        ledger=ledger,
        game_time=3.0,
        on_group_taken=signalled.append,
    )

    assert taken == ["a1"]
    assert ledger.origins() == {"a1": "G1"}
    assert "a1" in pool.user_leased
    assert signalled == ["s1"]


def test_apply_takeovers_records_a_free_unit_without_a_group() -> None:
    pool = UnitPool()
    unit = _unit("f1", (_order("MOVE", (50.0, 50.0)),))
    pool.sync_from_state([unit])
    groups = GroupManager(pool)
    ledger = TakeoverLedger()
    taken = apply_takeovers(
        units=(unit,),
        detector=UserTakeoverDetector(),
        groups=groups,
        pool=pool,
        ledger=ledger,
        game_time=2.0,
    )
    assert taken == ["f1"]
    assert ledger.free_taken_at() == {"f1": 2.0}
