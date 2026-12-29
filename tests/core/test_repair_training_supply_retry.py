"""T32A: blocked training must wait for observed supply, while extra supply stays explicit."""

from __future__ import annotations

from dataclasses import replace

import pytest

from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import GameState
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import CATALOG, building, raw, state, unit

RACES = (
    ("terran", "terran/scv", "terran/command_center", "terran/supply_depot"),
    ("protoss", "protoss/probe", "protoss/nexus", "protoss/pylon"),
    ("zerg", "zerg/drone", "zerg/hatchery", "zerg/overlord"),
)
OVERLORD_ABILITY = CATALOG.resolve("zerg/overlord").production_ability
assert OVERLORD_ABILITY


def _world(
    race: str,
    worker: str,
    hall: str,
    provider: str,
    *,
    owner: int = 0,
    progress: float | None = 0.2,
    queued: object = None,
    used: int = 15,
) -> GameState:
    halls = [building("h", hall, queue=() if queued is None else (queued,))]
    if race != "zerg":
        halls.append(building("pending", provider, owner=owner, progress=progress))
    return state(t=1, race=race, used=used, cap=15, units=[unit("w", worker)], buildings=halls)


def _pipeline(gs: GameState) -> tuple[LivePipeline, RecordingPort]:
    p = LivePipeline(LivePipelineConfig(race=gs.players[0].race, macro_enabled=False))
    port = RecordingPort(map_geometry=None)
    p.port = port
    p.on_raw_state(raw(gs))
    port.clear()
    return p, port


def _feed(p: LivePipeline, gs: GameState, tick: int) -> None:
    p.on_raw_state(raw(replace(gs, seq=tick, tick=tick, game_time=float(tick))))


def _supply(port: RecordingPort, provider: str) -> list:
    return [i for i in port.submitted if i.kind in {"build", "train"} and i.type_ref == provider]


def _assert_training_pending(p: LivePipeline, worker: str, count: int = 3) -> None:
    entries = p._macro_queue.entries()
    assert len(entries) == 1, "implicit supply must not create a second queued command"
    assert entries[0]["command"] == "train_unit"
    assert entries[0]["type_ref"] == worker
    assert entries[0]["count"] == count, "waiting must preserve the requested training quantity"


@pytest.mark.parametrize("race,worker,hall,provider", RACES[:2])
@pytest.mark.parametrize("progress", [0.0, 0.2])
@pytest.mark.parametrize("used", [15, 23])
def test_observed_structure_blocks_implicit_training_supply_retries(race, worker, hall, provider, progress, used):
    gs = _world(race, worker, hall, provider, progress=progress, used=used)
    p, port = _pipeline(gs)
    answer = p.train_unit_now(worker, 3)
    assert answer["ok"] and answer["queued"] and answer["message"]
    _assert_training_pending(p, worker)
    assert not _supply(port, provider), "training's implicit supply must respect an owned pending structure"
    for tick in (2, 3, 4):
        _feed(p, gs, tick)
        _assert_training_pending(p, worker)
    assert not _supply(port, provider), "draining blocked training must not issue supply every frame"
    assert not port.of_kind("train"), "supply-blocked training must remain queued"


@pytest.mark.parametrize(
    "queued",
    [
        "zerg/overlord",
        OVERLORD_ABILITY,
        {"type_ref": "zerg/overlord"},
        {"unit": "zerg/overlord"},
        {"ability": OVERLORD_ABILITY.lower()},
    ],
)
def test_observed_overlord_queue_blocks_implicit_training_supply_retries(queued):
    gs = _world(*RACES[2], queued=queued)
    p, port = _pipeline(gs)
    answer = p.train_unit_now("zerg/drone", 3)
    assert answer["ok"] and answer["queued"] and answer["message"]
    for tick in (2, 3, 4):
        _feed(p, gs, tick)
    _assert_training_pending(p, "zerg/drone")
    assert not _supply(port, "zerg/overlord"), "an observed overlord order already provides recovery"


@pytest.mark.parametrize("race,worker,hall,provider", RACES[:2])
@pytest.mark.parametrize("owner,progress", [(0, None), (0, 1.0), (1, 0.2), (-1, 0.2)])
def test_ready_or_foreign_structure_does_not_block_implicit_supply(race, worker, hall, provider, owner, progress):
    gs = _world(race, worker, hall, provider, owner=owner, progress=progress)
    p, port = _pipeline(gs)
    answer = p.train_unit_now(worker, 3)
    assert answer["ok"] and answer["queued"]
    assert len(_supply(port, provider)) == 1, "real supply recovery must remain possible"
    _assert_training_pending(p, worker)


@pytest.mark.parametrize("race,worker,hall,provider", RACES)
def test_explicit_extra_supply_remains_available_with_observed_pending(race, worker, hall, provider):
    gs = _world(race, worker, hall, provider, queued="zerg/overlord" if race == "zerg" else None)
    p, port = _pipeline(gs)
    answer = p.build_supply_now()
    assert answer["ok"] and answer.get("intents") == 1
    assert len(_supply(port, provider)) == 1, "an explicit extra-provider request is a different contract"


@pytest.mark.parametrize("race,worker,hall,provider", RACES)
def test_newly_observed_supply_stops_later_training_retry_side_effects(race, worker, hall, provider):
    pending = _world(race, worker, hall, provider, queued="zerg/overlord" if race == "zerg" else None)
    first = replace(pending, buildings=(building("h", hall),))
    p, port = _pipeline(first)
    answer = p.train_unit_now(worker, 3)
    assert answer["ok"] and answer["queued"]
    assert len(_supply(port, provider)) == 1, "no observed provider: the initial recovery may submit one"
    for tick in (2, 3, 4):
        _feed(p, pending, tick)
        _assert_training_pending(p, worker)
    assert len(_supply(port, provider)) == 1, "after observation, retry must wait rather than request extra supply"


def test_supply_completion_resumes_exact_requested_training_quantity():
    gs = _world(*RACES[0])
    p, port = _pipeline(gs)
    answer = p.train_unit_now("terran/scv", 3)
    assert answer["ok"] and answer["queued"]
    _assert_training_pending(p, "terran/scv")
    port.clear()
    for tick in (2, 3, 4):
        player = replace(gs.players[0], supply_cap=23, supply_used=15 + tick - 2)
        ready = replace(gs, players={0: player}, buildings=(gs.buildings[0], replace(gs.buildings[1], progress=1.0)))
        _feed(p, ready, tick)
    trained = [i for i in port.submitted if i.kind == "train" and i.type_ref == "terran/scv"]
    assert len(trained) == 3
    assert p._macro_queue.total() == 0
    assert not _supply(port, "terran/supply_depot")


@pytest.mark.parametrize("absence", ["provider_resources", "builder"])
def test_empty_supply_candidate_does_not_invent_observed_pending(absence: str):
    # An SCV costs 50, a depot costs 100: training can be supply-blocked even
    # when recovery is unaffordable. Neither case below contains a provider.
    workers = [unit("w", "terran/scv")] if absence == "provider_resources" else []
    gs = state(
        t=1,
        minerals=50 if absence == "provider_resources" else 1000,
        gas=0,
        used=15,
        cap=15,
        units=workers,
        buildings=[building("h", "terran/command_center")],
    )
    p, port = _pipeline(gs)
    answer = p.train_unit_now("terran/scv", 3)
    assert answer["ok"] and answer["queued"]
    assert not port.submitted
    _assert_training_pending(p, "terran/scv")
    message = answer["message"]
    assert "已观察到在途补给" not in message, "an empty plan is not evidence of an in-flight provider"
    assert "已提交" not in message, "no supply order was submitted"
    assert "等待" in message and "补给" in message
    _feed(p, gs, 2)
    assert not port.submitted
    _assert_training_pending(p, "terran/scv")
