"""Replay REAL game snapshots through the macro planner (P1: dead-branch hunt).

Why this file exists: the auto-macro never built a supply depot in an actual match, and
the entire suite stayed green because every fixture in test_macro.py built workers with no
orders - permanently idle, which is the one state a real worker is never in. Synthetic
fixtures encode what the author already believes.

These snapshots came off a real 420-second terran match with auto-macro on
(tools/dump_snapshots.py). The assertion is not "macro does something" but "every action
macro promises actually fires at some point in a real game" - a branch that never triggers
against real input is the shape of the bug that got through.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from game.catalog import GameCatalog
from game.state import GameState, PlayerState
from runtime.macro import MacroConfig, plan_macro, propose_macro
from tests.support.snapshots import REAL_SNAPSHOT, real_frames

# 加载器搬到 tests/support/snapshots.py：离线回放也要用同一份，抄两份就会漂。
FIXTURE = REAL_SNAPSHOT
CATALOG = GameCatalog.load_all()


@pytest.fixture(scope="module")
def snapshots() -> list[GameState]:
    frames = real_frames()
    if not frames:
        pytest.skip(f"no captured snapshots at {FIXTURE}; run tools/dump_snapshots.py")
    return frames


def _plan_all(snapshots: list[GameState]) -> list[tuple[float, list[Any]]]:
    config = MacroConfig(race="terran", worker_target=20, army_target=8)
    return [(s.game_time, plan_macro(s, CATALOG, config)) for s in snapshots]


def test_the_snapshots_look_like_a_real_game(snapshots: list[GameState]) -> None:
    """Guard the guard: if the capture degenerated, every assertion below is worthless."""
    assert len(snapshots) >= 5
    workers = [sum(1 for u in s.units if u.type_ref == "terran/scv" and u.owner == 0) for s in snapshots]
    assert max(workers) > min(workers), "worker count never changed; this is not a real game"
    busy = any(any(u.orders for u in s.units if u.owner == 0) for s in snapshots)
    assert busy, "no unit ever had an order - exactly the unreal fixture this file replaces"


def test_every_promised_macro_action_fires_at_least_once(snapshots: list[GameState]) -> None:
    """Real candidates cover training; readiness governs the executable plan.

    The completed-producer controls below are derived states, not new live evidence.
    """
    config = MacroConfig(race="terran", worker_target=20, army_target=8)
    seen: set[str] = set()
    ready_controls = 0
    unready_checked = 0
    for state in snapshots:
        candidates = propose_macro(state, CATALOG, config)
        planned = plan_macro(state, CATALOG, config)
        for candidate in candidates:
            if candidate.kind != "train":
                continue
            if candidate.type_ref == "terran/scv":
                seen.add("train_worker")
            if candidate.type_ref != "terran/marine":
                continue
            seen.add("train_army")
            producer_ref = candidate.unit_refs[0]
            producer = next(b for b in state.buildings if b.building_ref == producer_ref)
            if producer.progress is not None and producer.progress < 1.0:
                unready_checked += 1
                assert not any(
                    item.kind == "train" and item.type_ref == "terran/marine" and item.unit_refs == candidate.unit_refs
                    for item in planned
                ), "an unfinished producer must not receive a train order"
            # Change only the selected producer's progress; preserve real busy workers,
            # resources, orders and all captured fixtures on disk.
            ready = replace(
                state,
                buildings=tuple(
                    replace(b, progress=1.0) if b.building_ref == producer_ref else b for b in state.buildings
                ),
            )
            assert any(
                item.kind == "train" and item.type_ref == "terran/marine" and item.unit_refs == candidate.unit_refs
                for item in plan_macro(ready, CATALOG, config)
            ), "a completed-producer control must retain executable army coverage"
            ready_controls += 1
    assert {"train_worker", "train_army"} <= seen
    assert unready_checked > 0, "the readiness-negative regression must execute"
    assert ready_controls > 0, "the ready-producer positive control must execute"


def test_a_real_frame_with_a_ready_barracks_orders_marines(snapshots: list[GameState]) -> None:
    """Same shape, army branch: a READY barracks must still be used by the auto batch (T19).

    The capture's idle-barracks sample is at progress≈0.99, and T18's budget correctly
    refuses to train from an unfinished producer, so the readiness condition is constructed
    on top of real units/buildings here instead of being waited for.
    """
    late = [s for s in snapshots if any(b.type_ref == "terran/barracks" for b in s.buildings)]
    assert late, "no frame with a barracks"
    state = late[-1]
    barracks = next(b for b in state.buildings if b.type_ref == "terran/barracks")
    ready_barracks = replace(barracks, progress=1.0, production={})
    ready = GameState(
        seq=state.seq,
        game_time=state.game_time,
        tick=state.tick,
        players={
            0: PlayerState(
                player_id=0,
                race="terran",
                minerals=1000,
                vespene=1000,
                supply_used=5,
                supply_cap=60,
            )
        },
        units=state.units,
        buildings=tuple(ready_barracks if building is barracks else building for building in state.buildings),
        map_layers={},
    )
    intents = plan_macro(ready, CATALOG, MacroConfig(race="terran", worker_target=0, army_target=99))
    assert any(i.kind == "train" and i.type_ref == "terran/marine" for i in intents), [
        (i.kind, i.type_ref) for i in intents
    ]


def test_a_supply_blocked_frame_always_produces_a_depot(snapshots: list[GameState]) -> None:
    """The exact live symptom: blocked, rich, and doing nothing about it."""
    checked = 0
    for state in snapshots:
        player = state.players[0]
        if player.supply_cap - player.supply_used > 2 or player.minerals < 100:
            continue
        checked += 1
        intents = plan_macro(state, CATALOG, MacroConfig(race="terran", worker_target=20, army_target=8))
        assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents), (
            f"t={state.game_time:.0f}s supply={player.supply_used}/{player.supply_cap} "
            f"minerals={player.minerals} produced no depot"
        )
    if checked == 0:
        pytest.skip("no supply-blocked frame in this capture")


def test_planning_is_deterministic_on_real_input(snapshots: list[GameState]) -> None:
    first = [[(i.kind, i.type_ref) for i in intents] for _t, intents in _plan_all(snapshots)]
    second = [[(i.kind, i.type_ref) for i in intents] for _t, intents in _plan_all(snapshots)]
    assert first == second


def test_macro_never_orders_something_unaffordable(snapshots: list[GameState]) -> None:
    """Ordering what we cannot pay for is how apply errors pile up unnoticed."""
    for state in snapshots:
        player = state.players[0]
        for intent in plan_macro(state, CATALOG, MacroConfig(race="terran", worker_target=20, army_target=8)):
            if intent.type_ref is None:
                continue
            entry = CATALOG.units.get(intent.type_ref) or CATALOG.buildings.get(intent.type_ref)
            if entry is None:
                continue
            assert player.minerals >= entry.costs.get("minerals", 0), (
                f"t={state.game_time:.0f}s ordered {intent.type_ref} with {player.minerals} minerals"
            )


def _blocked(state: GameState) -> GameState:
    """A real frame, made supply blocked. The realism that matters is the WORKERS.

    The original bug needed exactly this combination: workers that are all mining (so none
    is idle) plus a supply block plus money. Sampling a real game every 40s almost never
    lands on such a frame - the live macro fixes the block within seconds - so the frame is
    constructed from real units rather than waited for.
    """
    player = state.players[0]
    return GameState(
        seq=state.seq,
        game_time=state.game_time,
        tick=state.tick,
        players={
            0: PlayerState(
                player_id=0,
                race=player.race,
                minerals=max(player.minerals, 400),
                vespene=player.vespene,
                supply_used=player.supply_cap,
                supply_cap=player.supply_cap,
            )
        },
        units=state.units,
        buildings=state.buildings,
        map_layers={},
    )


def test_a_real_frame_made_supply_blocked_orders_a_depot(snapshots: list[GameState]) -> None:
    """This is the assertion that would have caught the live stall.

    Every worker in these frames is mining, which is the state the synthetic fixtures never
    produced and the exact reason the old idle-worker gate never opened.
    """
    late = [s for s in snapshots if any(u.type_ref == "terran/scv" and u.owner == 0 for u in s.units)]
    assert late, "no frame with workers"
    for state in late[-4:]:
        blocked = _blocked(state)
        intents = plan_macro(blocked, CATALOG, MacroConfig(race="terran", worker_target=20, army_target=8))
        assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents), (
            f"t={state.game_time:.0f}s: supply blocked with {blocked.players[0].minerals} minerals and no depot ordered"
        )


def test_a_real_frame_with_no_production_building_orders_one(snapshots: list[GameState]) -> None:
    """Same shape, other branch: strip the barracks from a real frame and it must be rebuilt."""
    candidates = [s for s in snapshots if sum(1 for u in s.units if u.type_ref == "terran/scv") >= 12]
    if not candidates:
        pytest.skip("no frame with enough workers")
    state = candidates[-1]
    # T19: the batch budget allows one build per worker. With the capture's geysers present,
    # the unrelated refinery candidate reuses the same SCV and legitimately wins the single
    # slot, so this test isolates the production-building intent by removing that unrelated
    # gas candidate; the assertion itself (no production building -> order one) is unchanged.
    units = tuple(u for u in state.units if u.type_ref != "neutral/vespene_geyser")
    stripped = GameState(
        seq=state.seq,
        game_time=state.game_time,
        tick=state.tick,
        players={
            0: PlayerState(
                player_id=0,
                race="terran",
                minerals=max(state.players[0].minerals, 400),
                vespene=0,
                supply_used=5,
                supply_cap=30,
            )
        },
        units=units,
        buildings=tuple(b for b in state.buildings if b.type_ref != "terran/barracks"),
        map_layers={},
    )
    intents = plan_macro(stripped, CATALOG, MacroConfig(race="terran", worker_target=0, army_target=8))
    assert any(i.kind == "build" and i.type_ref == "terran/barracks" for i in intents)


def test_a_real_frame_exists_where_no_worker_is_idle(snapshots: list[GameState]) -> None:
    """Guards the guard: proves these fixtures have the property the synthetic ones lacked.

    The old code gated building on an IDLE worker. If some frame here had an idle worker,
    the tests above could pass under the old code too and would prove nothing.
    """
    all_busy = []
    for state in snapshots:
        workers = [u for u in state.units if u.owner == 0 and u.type_ref == "terran/scv"]
        if len(workers) >= 8 and all(w.orders for w in workers):
            all_busy.append(state.game_time)
    assert all_busy, (
        "no captured frame has every worker busy; these fixtures would not have caught "
        "the idle-worker gate, which is the whole reason they exist"
    )
