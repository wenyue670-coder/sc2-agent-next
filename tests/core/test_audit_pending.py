"""Blocked commands must retain quantity without multiplying dependency orders."""

from dataclasses import replace

from core.live_pipeline import LivePipeline, LivePipelineConfig
from core.macro_queue import MacroQueue
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import building, raw, state, unit


def pipeline(world):
    p = LivePipeline(LivePipelineConfig(race=world.players[0].race, macro_enabled=False))
    port = RecordingPort(map_geometry=None)
    p.port = port
    p.on_raw_state(raw(world))
    port.clear()
    return p, port


def feed(p, world, tick):
    p.on_raw_state(raw(replace(world, seq=tick, tick=tick, game_time=float(tick))))


def test_barracks_waits_for_pending_supply_and_keeps_requested_count():
    world = state(
        t=1,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("h", "terran/command_center"),
            building("s", "terran/supply_depot", progress=0.2),
        ],
    )
    p, port = pipeline(world)
    p.build_production_now(3)
    for tick in (2, 3, 4):
        feed(p, world, tick)
    assert not port.of_kind("build")
    assert p._macro_queue.entries() == [{"op": "macro_command", "command": "build_production", "count": 3}]


def test_training_waits_for_pending_prerequisite():
    world = state(
        t=1,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("h", "terran/command_center"),
            building("s", "terran/supply_depot"),
            building("b", "terran/barracks", progress=0.2),
        ],
    )
    p, port = pipeline(world)
    p.train_unit_now("terran/marine", 3)
    for tick in (2, 3, 4):
        feed(p, world, tick)
    assert not port.of_kind("build")
    assert p._macro_queue.total() == 3
    ready = replace(world, buildings=tuple(replace(b, progress=1.0) for b in world.buildings))
    feed(p, ready, 5)
    assert len(port.of_kind("train")) == 1
    assert p._macro_queue.total() == 2


def test_dependency_wait_covers_observation_latency_but_retries_failed_submission():
    world = state(
        t=1,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("h", "terran/command_center"),
            building("s", "terran/supply_depot"),
        ],
    )
    p, port = pipeline(world)
    p.train_unit_now("terran/marine", 1)
    for tick in (2, 3):
        feed(p, world, tick)
    assert len(port.of_kind("build")) == 1
    feed(p, world, 6)
    assert len(port.of_kind("build")) == 2, "an unobserved failed order must not block forever"


def test_morph_dependency_does_not_multiply_queued_mothers():
    world = state(
        t=1,
        race="zerg",
        buildings=[
            building("h", "zerg/hatchery", queue=("zerg/drone",)),
            building("p", "zerg/spawning_pool"),
            building("n", "zerg/baneling_nest"),
        ],
    )
    p, port = pipeline(world)
    p.train_unit_now("zerg/baneling", 1)
    for tick in (2, 3, 4):
        feed(p, world, tick)
    entries = p._macro_queue.entries()
    assert sum(e["count"] for e in entries if e.get("type_ref") == "zerg/zergling") == 1
    assert sum(e["count"] for e in entries if e.get("type_ref") == "zerg/baneling") == 1


def test_reentrant_drain_preserves_one_entry_per_key():
    queue = MacroQueue()
    queue.enqueue({"command": "train_unit", "type_ref": "terran/marine", "count": 10})
    calls = []

    def blocked(payload):
        calls.append(payload["count"])
        queue.enqueue(payload)
        return {"ok": True, "queued": True}

    for _ in range(3):
        queue.drain(blocked)
        assert len(queue) == 1
        assert queue.total() == 10
    assert calls == [8, 8, 8]


def test_runtime_quantity_above_cap_is_queued_without_losing_units():
    world = state(
        t=1,
        buildings=[
            building("h", "terran/command_center"),
            building("s", "terran/supply_depot"),
            building("b", "terran/barracks"),
        ],
    )
    p, port = pipeline(world)
    result = p.runtime_handler(
        {"op": "macro_command", "command": "train_unit", "type_ref": "terran/marine", "count": 10}
    )
    assert result["ok"]
    assert len(port.of_kind("train")) == 1
    assert p._macro_queue.total() == 9


def test_singular_queued_requests_spend_only_one_per_drain():
    for command in ("expand", "build_air", "build_supply"):
        queue = MacroQueue()
        queue.enqueue({"command": command, "count": 3})
        queue.drain(lambda payload: {"ok": True})
        assert queue.total() == 2


def test_air_build_request_completes_its_prerequisite_chain_without_automation():
    base = [
        building("h", "terran/command_center"),
        building("s", "terran/supply_depot"),
        building("b", "terran/barracks"),
    ]
    world = state(t=1, units=[unit("w", "terran/scv")], buildings=base)
    p, port = pipeline(world)
    assert p.build_air_production_now()["queued"]
    assert port.type_refs("build") == ["terran/factory"]
    pending = replace(world, buildings=(*base, building("f", "terran/factory", progress=0.2)))
    for tick in (2, 3, 4):
        feed(p, pending, tick)
    assert port.type_refs("build") == ["terran/factory"]
    ready = replace(world, buildings=(*base, building("f", "terran/factory")))
    feed(p, ready, 5)
    assert port.type_refs("build") == ["terran/factory", "terran/starport"]
    assert not p._macro_queue


def test_structure_batch_keeps_requests_above_the_placement_batch_limit():
    world = state(
        t=1, units=[unit(str(i), "terran/scv") for i in range(4)], buildings=[building("h", "terran/command_center")]
    )
    p, port = pipeline(world)
    assert p.runtime_handler(
        {"op": "macro_command", "command": "build_structure", "type_ref": "terran/bunker", "count": 10}
    )["ok"]
    assert len(port.of_kind("build")) + p._macro_queue.total() == 10
