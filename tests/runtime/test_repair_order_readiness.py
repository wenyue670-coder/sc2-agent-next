"""T21: training plans must respect producer readiness and the shared prerequisite facts."""

from __future__ import annotations

from runtime.orders import _completed_buildings, plan_training
from tests.support.repair_fixtures import CATALOG, building, state


def _barracks_plan(*buildings, count=1):
    gs = state(minerals=1000, gas=1000, used=0, cap=10, buildings=list(buildings))
    return gs, plan_training(CATALOG, gs, "terran/marine", count=count)


def test_unfinished_producer_is_queued_not_trained():
    # The completed barracks is busy; the only idle candidate is still under construction.
    _gs, plan = _barracks_plan(
        building("done", "terran/barracks", queue=["BARRACKSTRAIN_MARINE"]),
        building("building", "terran/barracks", progress=0.2),
    )
    assert plan.kind == "queue"
    assert plan.producer_refs == ()
    assert plan.count == 1


def test_completed_idle_producer_trains():
    _gs, plan = _barracks_plan(building("done", "terran/barracks", progress=1.0))
    assert plan.kind == "train"
    assert plan.producer_refs == ("done",)


def test_progress_none_keeps_the_legacy_ready_contract():
    _gs, plan = _barracks_plan(building("done", "terran/barracks", progress=None))
    assert plan.kind == "train"
    assert plan.producer_refs == ("done",)


def test_enemy_producer_is_not_our_capacity():
    _gs, plan = _barracks_plan(
        building("own", "terran/barracks", progress=1.0),
        building("enemy", "terran/barracks", owner=1, progress=1.0),
    )
    assert plan.kind == "train"
    assert plan.producer_refs == ("own",)


def test_busy_completed_producer_still_queues():
    _gs, plan = _barracks_plan(building("busy", "terran/barracks", queue=["BARRACKSTRAIN_MARINE"]))
    assert plan.kind == "queue"
    assert plan.producer_refs == ()


def test_only_ready_producers_are_used_in_a_mixed_batch():
    gs = state(
        minerals=1000,
        gas=1000,
        used=0,
        cap=10,
        buildings=[
            building("ready", "terran/barracks", progress=1.0),
            building("building", "terran/barracks", progress=0.2),
        ],
    )
    plan = plan_training(CATALOG, gs, "terran/marine", count=2)
    assert plan.kind == "train"
    assert plan.producer_refs == ("ready",)
    assert plan.count == 2
    assert "另外" in plan.message


def test_completed_upgrade_satisfies_the_shared_prerequisite_facts():
    # Real catalog fixture: protoss/warp_gate requires the warp_gate_research upgrade, which
    # is a completed upgrade (state.upgrades), not a building.
    gs = state(
        minerals=1000,
        gas=1000,
        used=0,
        cap=10,
        buildings=[building("g1", "protoss/gateway")],
        upgrades=("protoss/warp_gate_research",),
    )
    plan = plan_training(CATALOG, gs, "protoss/warp_gate")
    assert plan.kind != "prerequisite"
    assert plan.missing == ()
    assert "protoss/warp_gate_research" not in plan.missing
    # _completed_buildings keeps its building-only meaning and never absorbs upgrades.
    assert "protoss/warp_gate_research" not in _completed_buildings(gs)
    assert "protoss/gateway" in _completed_buildings(gs)


def test_missing_building_is_reported_without_the_upgrade_fact():
    gs = state(
        minerals=1000,
        gas=1000,
        used=0,
        cap=10,
        buildings=[building("g1", "protoss/gateway")],
    )
    plan = plan_training(CATALOG, gs, "protoss/warp_gate")
    assert plan.kind == "prerequisite"
    assert "protoss/warp_gate_research" in plan.missing
