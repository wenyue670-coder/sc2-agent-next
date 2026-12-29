"""T20: automatic supply candidates must respect already observed in-flight supply.

Only the automatic ``plan_macro`` batch is filtered; ``propose_macro`` keeps the explicit
"build one more" candidate semantics (players may really want another depot/pylon/overlord).
"""

from __future__ import annotations

import pytest

from runtime.macro import MacroConfig, plan_macro, propose_macro
from tests.support.repair_fixtures import CATALOG, building, state, unit

OVERLORD = "zerg/overlord"
OVERLORD_ABILITY = CATALOG.resolve(OVERLORD).production_ability
assert OVERLORD_ABILITY, "catalog must expose the overlord production ability"


def _config(race: str = "terran", *, worker_target: int = 0, army_target: int = 0) -> MacroConfig:
    return MacroConfig(race=race, worker_target=worker_target, army_target=army_target)


def _has(candidates, *, kind: str | None = None, type_ref: str | None = None) -> bool:
    return any(c.kind == kind and c.type_ref == type_ref for c in candidates)


# --- reference tests (propose semantics assertion added per T20) ---------------------------


def test_observed_pending_supply_suppresses_automatic_duplicate():
    gs = state(
        used=15,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("pending", "terran/supply_depot", progress=0.2),
        ],
    )
    intents = plan_macro(gs, CATALOG, MacroConfig(worker_target=0, army_target=0))
    assert not any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents)
    # The explicit candidate view still offers the extra supply; only auto scheduling filters.
    candidates = propose_macro(gs, CATALOG, MacroConfig(worker_target=0, army_target=0))
    assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in candidates)


def test_enemy_pending_supply_does_not_suppress_ours():
    gs = state(
        used=15,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("pending", "terran/supply_depot", owner=1, progress=0.2),
        ],
    )
    intents = plan_macro(gs, CATALOG, MacroConfig(worker_target=0, army_target=0))
    assert any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in intents)


# --- Terran / Protoss: our own unfinished same-type structure is pending -------------------


@pytest.mark.parametrize(
    "race,hall,worker,provider",
    [
        ("terran", "terran/command_center", "terran/scv", "terran/supply_depot"),
        ("protoss", "protoss/nexus", "protoss/probe", "protoss/pylon"),
    ],
    ids=["terran-depot", "protoss-pylon"],
)
def test_own_unfinished_supply_structure_suppresses_auto_duplicate(race, hall, worker, provider):
    gs = state(
        race=race,
        used=15,
        cap=15,
        units=[unit("w", worker)],
        buildings=[building("h", hall), building("pending", provider, progress=0.2)],
    )
    planned = plan_macro(gs, CATALOG, _config(race))
    assert not _has(planned, kind="build", type_ref=provider)
    candidates = propose_macro(gs, CATALOG, _config(race))
    assert _has(candidates, kind="build", type_ref=provider), "propose_macro must keep the explicit candidate"


@pytest.mark.parametrize("owner", [1, -1], ids=["enemy", "neutral"])
def test_non_owned_unfinished_supply_structure_never_suppresses(owner):
    gs = state(
        used=15,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("pending", "terran/supply_depot", owner=owner, progress=0.2),
        ],
    )
    planned = plan_macro(gs, CATALOG, _config("terran"))
    assert _has(planned, kind="build", type_ref="terran/supply_depot")


@pytest.mark.parametrize("progress,pending", [(None, False), (0.0, True), (0.5, True), (1.0, False)])
def test_progress_boundaries_for_own_supply_structure(progress, pending):
    gs = state(
        used=15,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("x", "terran/supply_depot", progress=progress),
        ],
    )
    planned = plan_macro(gs, CATALOG, _config("terran"))
    assert _has(planned, kind="build", type_ref="terran/supply_depot") is (not pending)


# --- Zerg: an own production queue entry for the same supply unit is pending --------------


def _zerg_state(*, own_queue=(), enemy_queue=(), own_progress: float = 1.0, enemy_owner=None):
    buildings = [building("h", "zerg/hatchery", progress=own_progress, queue=list(own_queue))]
    if enemy_queue:
        buildings.append(building("eh", "zerg/hatchery", owner=1, queue=list(enemy_queue)))
    return state(race="zerg", used=15, cap=15, buildings=buildings)


@pytest.mark.parametrize(
    "entry",
    [
        "zerg/overlord",
        OVERLORD_ABILITY,
        {"type_ref": "zerg/overlord"},
        {"unit": "zerg/overlord"},
        {"ability": OVERLORD_ABILITY},
    ],
    ids=["stable-id", "catalog-ability", "dict-type-ref", "dict-unit", "dict-ability"],
)
def test_own_queued_overlord_suppresses_auto_duplicate(entry):
    gs = _zerg_state(own_queue=[entry])
    planned = plan_macro(gs, CATALOG, _config("zerg"))
    assert not _has(planned, kind="train", type_ref=OVERLORD)
    candidates = propose_macro(gs, CATALOG, _config("zerg"))
    assert _has(candidates, kind="train", type_ref=OVERLORD), "propose_macro must keep the explicit candidate"


@pytest.mark.parametrize("enemy_owner", [1, -1], ids=["enemy", "neutral"])
def test_queued_overlord_in_foreign_building_does_not_suppress(enemy_owner):
    gs = state(
        race="zerg",
        used=15,
        cap=15,
        buildings=[
            building("h", "zerg/hatchery"),
            building("eh", "zerg/hatchery", owner=enemy_owner, queue=["zerg/overlord"]),
        ],
    )
    planned = plan_macro(gs, CATALOG, _config("zerg"))
    assert _has(planned, kind="train", type_ref=OVERLORD)


def test_zerg_without_queued_overlord_still_queues_one():
    gs = _zerg_state()
    planned = plan_macro(gs, CATALOG, _config("zerg"))
    assert _has(planned, kind="train", type_ref=OVERLORD)


def test_completed_own_depot_does_not_suppress_supply():
    # A finished provider must not block the next one when supply is still tight.
    gs = state(
        used=15,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("done", "terran/supply_depot", progress=1.0),
        ],
    )
    planned = plan_macro(gs, CATALOG, _config("terran"))
    assert _has(planned, kind="build", type_ref="terran/supply_depot")


# --- filter placement: the pending depot must not have eaten the batch budget -------------


def test_pending_supply_is_filtered_before_the_budget_not_after():
    """Wrong wiring order (budget first, drop later) would spend 100 minerals on the depot
    and then return an empty plan; filtering first must still leave the SCV affordable."""
    gs = state(
        minerals=100,
        gas=0,
        used=14,
        cap=15,
        units=[unit("w", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("pending", "terran/supply_depot", progress=0.2),
        ],
    )
    config = MacroConfig(worker_target=16, army_target=0)
    before = (gs.players[0].minerals, gs.players[0].supply_used, gs.players[0].supply_cap)
    planned = plan_macro(gs, CATALOG, config)

    assert not _has(planned, kind="build", type_ref="terran/supply_depot")
    assert sum(1 for intent in planned if intent.kind == "train" and intent.type_ref == "terran/scv") == 1
    # Read-only: the original state/candidates remain unchanged.
    assert (gs.players[0].minerals, gs.players[0].supply_used, gs.players[0].supply_cap) == before
    candidates = propose_macro(gs, CATALOG, config)
    assert _has(candidates, kind="build", type_ref="terran/supply_depot")
