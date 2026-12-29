"""T32C: autonomous macro executors must respect the current user lease."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import GameState
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import building, raw, state, unit

RACES = (
    ("terran", "terran/scv", "terran/command_center", "terran/supply_depot", "terran/refinery"),
    ("protoss", "protoss/probe", "protoss/nexus", "protoss/pylon", "protoss/assimilator"),
    ("zerg", "zerg/drone", "zerg/hatchery", "zerg/overlord", "zerg/extractor"),
)


def _worker(ref: str, type_ref: str, *, taken: bool):
    order = {"ability": "MOVE", "target_point": {"x": 90.0, "y": 90.0}} if taken else {"ability": "HARVEST_GATHER"}
    return unit(ref, type_ref, orders=(order,))


def _pipeline(race: str, worker_target: int, *, auto: bool = True) -> tuple[LivePipeline, RecordingPort]:
    p = LivePipeline(
        LivePipelineConfig(
            race=race, macro_enabled=auto, worker_target=worker_target, min_marines=0, macro_interval=0.1
        )
    )
    port = RecordingPort(map_geometry=None)
    p.port = port
    return p, port


def _feed(p: LivePipeline, gs: GameState, tick: int, game_time: float) -> None:
    p.on_raw_state(raw(replace(gs, seq=tick, tick=tick, game_time=game_time)))


@pytest.mark.parametrize("race,worker,hall,provider,gas_type", RACES)
def test_same_frame_detected_takeover_is_not_an_automatic_executor(race, worker, hall, provider, gas_type):
    taken = _worker("player", worker, taken=True)
    gs = state(t=1, race=race, used=14, cap=15, units=[taken], buildings=[building("h", hall)])
    p, port = _pipeline(race, 1)
    _feed(p, gs, 1, 1.0)
    assert p.pool is not None and "player" in p.pool.user_leased
    assert p._takeover.free_taken_at()["player"] == 1.0
    assert not any("player" in i.unit_refs for i in port.submitted), (
        "same-frame user lease must constrain macro execution"
    )
    assert p._last_enriched is not None and p._last_enriched.units == gs.units


@pytest.mark.parametrize("race,worker,hall,provider,gas_type", RACES)
def test_another_busy_but_available_worker_is_selected_before_budget(race, worker, hall, provider, gas_type):
    workers = [_worker("player", worker, taken=True)] + [_worker(f"w{i}", worker, taken=False) for i in range(11)]
    bs = [building("h", hall)]
    if race != "zerg":
        bs.append(building("ready_supply", provider))
    gs = state(t=1, race=race, used=14, cap=15, minerals=1000, gas=0, units=workers, buildings=bs)
    p, port = _pipeline(race, 12)
    _feed(p, gs, 1, 1.0)
    assert p.pool is not None and "player" in p.pool.user_leased and "w0" in p.pool.free
    worker_refs = {u.unit_ref for u in workers}
    worker_intents = [i for i in port.submitted if any(ref in worker_refs for ref in i.unit_refs)]
    assert worker_intents, "excluding a taken first choice must still allow a different available worker"
    assert all("player" not in i.unit_refs for i in port.submitted)
    assert any("w0" in i.unit_refs for i in worker_intents)


@pytest.mark.parametrize("race,worker,hall,provider,gas_type", RACES)
def test_gas_construction_uses_an_available_worker_including_zerg_consumption(race, worker, hall, provider, gas_type):
    workers = [_worker("player", worker, taken=True)] + [_worker(f"w{i}", worker, taken=False) for i in range(11)]
    geyser = unit("geyser", "neutral/vespene_geyser", owner=-1)
    gs = state(t=1, race=race, used=10, cap=50, units=[*workers, geyser], buildings=[building("h", hall)])
    p, port = _pipeline(race, 12)
    _feed(p, gs, 1, 1.0)
    gas = [i for i in port.submitted if i.type_ref == gas_type]
    assert gas and all(i.unit_refs == ("w0",) for i in gas)
    assert all("player" not in i.unit_refs for i in port.submitted)


@pytest.mark.parametrize("race,worker,hall,provider,gas_type", RACES)
def test_all_workers_taken_do_not_break_gas_construction_or_get_reassigned(race, worker, hall, provider, gas_type):
    workers = [_worker(f"p{i}", worker, taken=True) for i in range(12)]
    geyser = unit("geyser", "neutral/vespene_geyser", owner=-1)
    gs = state(t=1, race=race, used=10, cap=50, units=[*workers, geyser], buildings=[building("h", hall)])
    p, port = _pipeline(race, 12)
    _feed(p, gs, 1, 1.0)
    protected = {u.unit_ref for u in workers}
    assert p.pool is not None and set(p.pool.user_leased) == protected
    assert all(not (protected & set(i.unit_refs)) for i in port.submitted)
    assert not any(i.type_ref == gas_type for i in port.submitted), (
        "an empty eligible-worker set is not construction capacity"
    )


@pytest.mark.parametrize("race,worker,hall,provider,gas_type", RACES)
def test_taken_workers_still_count_towards_the_observed_worker_target(race, worker, hall, provider, gas_type):
    workers = [_worker("p0", worker, taken=True), _worker("p1", worker, taken=True)]
    gs = state(t=1, race=race, used=10, cap=50, units=workers, buildings=[building("h", hall)])
    p, port = _pipeline(race, 2)
    _feed(p, gs, 1, 1.0)
    assert p.pool is not None and set(p.pool.user_leased) == {"p0", "p1"}
    assert not any(i.kind == "train" and i.type_ref == worker for i in port.submitted), (
        "a leased worker still exists in the world"
    )
    assert p._last_enriched is not None and p._last_enriched.units == gs.units


@pytest.mark.parametrize("race,worker,hall,provider,gas_type", RACES)
def test_gas_harvesting_uses_an_available_worker_instead_of_the_taken_first_worker(
    race, worker, hall, provider, gas_type
):
    workers = [_worker("player", worker, taken=True)] + [_worker(f"w{i}", worker, taken=False) for i in range(11)]
    refinery = replace(building("gas", gas_type), assigned_harvesters=0, ideal_harvesters=3)
    gs = state(t=1, race=race, used=10, cap=50, units=workers, buildings=[building("h", hall), refinery])
    p, port = _pipeline(race, 12)
    _feed(p, gs, 1, 1.0)
    gather = [i for i in port.submitted if i.kind == "use_ability" and i.params.get("ability") == "HARVEST_GATHER"]
    assert gather, "unprotected workers may still be sent to gas"
    assert all("player" not in i.unit_refs for i in port.submitted)


def test_busy_free_takeover_remains_protected_then_returns_under_the_existing_idle_rule():
    gs = state(
        t=1,
        used=14,
        cap=15,
        units=[_worker("player", "terran/scv", taken=True)],
        buildings=[building("h", "terran/command_center")],
    )
    p, port = _pipeline("terran", 1)
    for tick, game_time in ((1, 1.0), (2, 2.0), (3, 10.0)):
        _feed(p, gs, tick, game_time)
        assert p.pool is not None and "player" in p.pool.user_leased
        assert not any("player" in i.unit_refs for i in port.submitted)
    idle = replace(gs, units=(unit("player", "terran/scv"),))
    _feed(p, idle, 4, 10.1)
    assert p.pool is not None and "player" in p.pool.user_leased
    assert not any("player" in i.unit_refs for i in port.submitted)
    _feed(p, idle, 5, 18.2)
    assert "player" in p.pool.free and "player" not in p.pool.user_leased
    assert any("player" in i.unit_refs for i in port.submitted), (
        "macro may use the worker after the existing ledger returns it"
    )


def test_group_takeover_uses_the_existing_group_return_delay():
    idle = state(
        t=1, used=14, cap=15, units=[unit("player", "terran/scv")], buildings=[building("h", "terran/command_center")]
    )
    p, port = _pipeline("terran", 1, auto=False)
    _feed(p, idle, 1, 1.0)
    assert p.pool is not None and p.groups is not None
    p.groups.create_group("g", {"terran/scv": {"min": 1, "target": 1, "max": 1}}, list(idle.units))
    p.groups.attach_strategy("g", "test-owner")  # Only active groups accept returned units.
    p.config.macro_enabled = True
    moving = replace(idle, units=(_worker("player", "terran/scv", taken=True),))
    _feed(p, moving, 2, 2.0)
    assert "player" in p.pool.user_leased and p._takeover.origins()["player"] == "g"
    _feed(p, idle, 3, 3.0)
    assert "player" in p.pool.user_leased
    assert not any("player" in i.unit_refs for i in port.submitted)
    _feed(p, idle, 4, 7.1)
    assert "player" in p.pool.user_leased, "group return waits five seconds after observed idle at t=3"
    _feed(p, idle, 5, 8.1)
    assert "player" not in p.pool.user_leased and "player" in p.pool.flow_leased["g"]
    assert any("player" in i.unit_refs for i in port.submitted)


@pytest.mark.parametrize("alternative", [False, True])
def test_implicit_training_supply_retries_also_respect_the_current_user_lease(alternative: bool):
    workers = [_worker("player", "terran/scv", taken=True)]
    if alternative:
        workers.append(_worker("other", "terran/scv", taken=False))
    gs = state(t=1, used=15, cap=15, units=workers, buildings=[building("h", "terran/command_center")])
    p, port = _pipeline("terran", len(workers), auto=False)
    _feed(p, gs, 1, 1.0)
    assert p.pool is not None and "player" in p.pool.user_leased
    answer = p.train_unit_now("terran/scv", 3)
    assert answer["ok"] and answer["queued"] and answer["message"]
    _feed(p, gs, 2, 2.0)
    assert all("player" not in i.unit_refs for i in port.submitted)
    assert p._macro_queue.total() == 3
    supply = [i for i in port.submitted if i.type_ref == "terran/supply_depot"]
    assert bool(supply) is alternative
    if alternative:
        assert all(i.unit_refs == ("other",) for i in supply)
