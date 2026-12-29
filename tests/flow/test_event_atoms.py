"""Event atom tests (ADR-0033): slot scoping, strategy-lifetime accumulation, consumption.

The old implementation accepted a slot argument and ignored it, so one unit taking damage
made ``under_attack`` true for every slot. These tests pin the corrected scoping and the
lifecycle of strategy-level events.
"""

from __future__ import annotations

from flow.atoms import EvaluationContext, apply_action, eval_predicate
from flow.compiler import compile_strategy
from flow.schemas import BranchSpec, SlotSpec, StepSpec, StrategySpec
from game import GameState, PlayerState, Point2, UnitInstance
from runtime.event_source import EVENT_TOOK_DAMAGE, EVENT_USER_CANCEL, EventTracker
from runtime.executor import FlowRuntimeExecutor
from runtime.group_manager import GroupManager
from runtime.unit_pool import UnitPool


def _unit(ref: str, owner: int = 0, pos: tuple[float, float] = (30.0, 30.0), hp: float = 45.0) -> UnitInstance:
    return UnitInstance(
        unit_ref=ref,
        type_ref="terran/marine",
        owner=owner,
        pos=Point2(*pos),
        hp=hp,
        hp_max=45.0,
    )


def _state(units: tuple[UnitInstance, ...], seq: int = 1) -> GameState:
    return GameState(
        seq=seq,
        game_time=float(seq),
        tick=seq,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=1, supply_cap=15)},
        units=units,
        buildings=(),
        map_layers={},
    )


def _ctx(**kwargs) -> EvaluationContext:
    return EvaluationContext(game_state=_state((_unit("a1"), _unit("b1"))), **kwargs)


# ---- slot scoping -----------------------------------------------------------------


def test_under_attack_is_scoped_to_the_slot() -> None:
    ctx = _ctx(
        groups={"alpha": ["a1"], "bravo": ["b1"]},
        unit_events={"a1": frozenset({EVENT_TOOK_DAMAGE})},
    )
    assert eval_predicate({"op": "under_attack", "args": ["alpha"]}, ctx) is True
    assert eval_predicate({"op": "under_attack", "args": ["bravo"]}, ctx) is False


def test_engaged_is_scoped_to_the_slot() -> None:
    ctx = _ctx(
        groups={"alpha": ["a1"], "bravo": ["b1"]},
        unit_events={"b1": frozenset({"engaged"})},
    )
    assert eval_predicate({"op": "engaged", "args": ["alpha"]}, ctx) is False
    assert eval_predicate({"op": "engaged", "args": ["bravo"]}, ctx) is True


def test_event_atoms_are_false_without_an_event_source() -> None:
    """Documented degradation stays available for offline fixtures."""
    ctx = _ctx(groups={"alpha": ["a1"]})
    assert eval_predicate({"op": "engaged", "args": ["alpha"]}, ctx) is False
    assert eval_predicate({"op": "under_attack", "args": ["alpha"]}, ctx) is False
    assert eval_predicate({"op": "event_occurred", "args": ["unit_lost"]}, ctx) is False
    assert eval_predicate({"op": "user_cancel"}, ctx) is False


def test_empty_slot_is_never_engaged() -> None:
    ctx = _ctx(groups={"alpha": []}, unit_events={"a1": frozenset({"engaged"})})
    assert eval_predicate({"op": "engaged", "args": ["alpha"]}, ctx) is False


def test_damaged_by_is_scoped_to_the_slot_and_the_type() -> None:
    ctx = _ctx(
        groups={"alpha": ["a1"], "bravo": ["b1"]},
        unit_damage_sources={
            "a1": frozenset({"zerg/zergling"}),
            "b1": frozenset({"zerg/mutalisk"}),
        },
    )
    assert eval_predicate({"op": "damaged_by", "args": ["alpha", "zerg/zergling"]}, ctx) is True
    assert eval_predicate({"op": "damaged_by", "args": ["bravo", "zerg/zergling"]}, ctx) is False
    assert eval_predicate({"op": "damaged_by", "args": ["alpha", "zerg/mutalisk"]}, ctx) is False


def test_damaged_by_is_false_without_attribution_data() -> None:
    ctx = _ctx(groups={"alpha": ["a1"]})
    assert eval_predicate({"op": "damaged_by", "args": ["alpha", "zerg/zergling"]}, ctx) is False


# ---- strategy-level events --------------------------------------------------------


def test_event_occurred_reads_the_strategy_event_set() -> None:
    ctx = _ctx(events={"unit_lost"})
    assert eval_predicate({"op": "event_occurred", "args": ["unit_lost"]}, ctx) is True
    assert eval_predicate({"op": "event_occurred", "args": ["order_completed"]}, ctx) is False


def test_user_cancel_reads_the_injected_event() -> None:
    ctx = _ctx(events={EVENT_USER_CANCEL})
    assert eval_predicate({"op": "user_cancel"}, ctx) is True


def test_clear_event_consumes_a_sticky_event() -> None:
    ctx = _ctx(events={"unit_lost", "engaged"})
    apply_action({"op": "clear_event", "args": ["unit_lost"]}, ctx)
    assert eval_predicate({"op": "event_occurred", "args": ["unit_lost"]}, ctx) is False
    assert eval_predicate({"op": "event_occurred", "args": ["engaged"]}, ctx) is True
    # Clearing something that never happened is a no-op, not an error.
    apply_action({"op": "clear_event", "args": ["never_happened"]}, ctx)


# ---- executor integration ---------------------------------------------------------


def _reactive_strategy() -> StrategySpec:
    """Exits as soon as its slot reports damage - useless without event data."""
    return StrategySpec(
        id="reactive",
        version=1,
        group_slots=[SlotSpec(name="main")],
        initial_step="watch",
        steps=[
            StepSpec(
                step_id="watch",
                branches=[
                    BranchSpec(
                        branch_id="b_hit",
                        when={"op": "under_attack", "args": ["main"]},
                        do=[{"op": "exit_strategy", "args": ["failed", "UNITS_LOST"]}],
                    ),
                    BranchSpec(
                        branch_id="b_idle",
                        when=None,
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {
                                    "slot": "main",
                                    "type": "terran/marine",
                                    "action": "hold_position",
                                    "params": {},
                                },
                            }
                        ],
                    ),
                ],
            )
        ],
        edges=[],
    )


def _executor_with_group(units: tuple[UnitInstance, ...]) -> FlowRuntimeExecutor:
    pool = UnitPool()
    pool.sync_from_state(list(units))
    groups = GroupManager(pool)
    groups.create_group("G1", {"terran/marine": {"min": 1, "target": 2, "max": 2}}, list(units))
    executor = FlowRuntimeExecutor(groups)
    executor.attach("s1", compile_strategy(_reactive_strategy()), ["G1"])
    return executor


def test_events_reach_a_strategy_and_drive_a_branch() -> None:
    units = (_unit("m1"), _unit("m2"))
    executor = _executor_with_group(units)
    tracker = EventTracker()

    healthy = _state(units, seq=1)
    executor.step(healthy, events=tracker.observe(healthy))
    assert executor.strategies["s1"].status == "RUNNING"

    wounded_units = (_unit("m1", hp=20.0), _unit("m2"))
    wounded = _state(wounded_units, seq=2)
    executor.step(wounded, events=tracker.observe(wounded))
    state = executor.strategies["s1"]
    assert state.status == "FAILED"
    assert state.last_exit is not None and state.last_exit["reason"] == "UNITS_LOST"


def test_frame_events_accumulate_over_the_strategy_life() -> None:
    units = (_unit("m1"), _unit("m2"))
    executor = _executor_with_group(units)
    tracker = EventTracker()
    frames = [
        _state(units, seq=1),
        _state((_unit("m1", hp=20.0), _unit("m2")), seq=2),
        _state((_unit("m1", hp=20.0), _unit("m2")), seq=3),
    ]
    for frame in frames:
        executor.step(frame, events=tracker.observe(frame))
    observed = executor.strategies["s1"].observed_events
    assert EVENT_TOOK_DAMAGE in observed, sorted(observed)


def test_signal_event_targets_one_instance_or_all_running() -> None:
    units = (_unit("m1"),)
    executor = _executor_with_group(units)
    assert executor.signal_event(EVENT_USER_CANCEL, "s1") == 1
    assert EVENT_USER_CANCEL in executor.strategies["s1"].observed_events
    executor.strategies["s1"].observed_events.clear()
    assert executor.signal_event(EVENT_USER_CANCEL) == 1
    assert EVENT_USER_CANCEL in executor.strategies["s1"].observed_events
    assert executor.signal_event(EVENT_USER_CANCEL, "missing_instance") == 0


def test_reload_clears_the_event_stream() -> None:
    units = (_unit("m1"),)
    executor = _executor_with_group(units)
    executor.signal_event("unit_lost", "s1")
    executor.reload_strategy("s1", compile_strategy(_reactive_strategy()), ["G1"])
    assert executor.strategies["s1"].observed_events == set(), "a reloaded strategy starts a new life"
