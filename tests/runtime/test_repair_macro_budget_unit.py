"""T18: unit tests for the side-effect-free macro batch budgeter.

``select_macro_intents`` is not wired into ``plan_macro`` yet (that is T19), so these tests
feed it hand-built ``Intent`` lists and pin the batch ledger on its own.  A rejected
candidate must never consume minerals, gas, supply or its execution ref.
"""

from __future__ import annotations

from game.events import Intent
from runtime.macro_budget import select_macro_intents
from tests.support.repair_fixtures import CATALOG, building, state, unit


def _intent(
    kind: str,
    type_ref: str | None,
    refs: tuple[str, ...],
    *,
    target=None,
    params=None,
) -> Intent:
    return Intent(kind=kind, type_ref=type_ref, unit_refs=refs, target=target, params=params or {}, reason="test")


def _terran_state(**kwargs):
    defaults = {
        "minerals": 100,
        "gas": 0,
        "used": 10,
        "cap": 20,
        "units": [unit(f"w{i}", "terran/scv") for i in range(3)],
        "buildings": [
            building("cc", "terran/command_center"),
            building("bar", "terran/barracks"),
        ],
    }
    defaults.update(kwargs)
    return state(**defaults)


def _accepted_types(accepted: list[Intent]) -> list[str]:
    return [str(intent.type_ref) for intent in accepted]


def test_batch_accepts_first_item_then_rejects_the_one_that_no_longer_fits() -> None:
    gs = _terran_state(minerals=100)
    candidates = [
        _intent("build", "terran/supply_depot", ("w0",)),  # 100 minerals
        _intent("build", "terran/refinery", ("w1",)),  # 75 minerals, no budget left
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert _accepted_types(accepted) == ["terran/supply_depot"]


def test_zero_gas_rejects_the_gas_item_and_still_allows_cheaper_later_items() -> None:
    gs = _terran_state(minerals=200, gas=0)
    candidates = [
        _intent("build", "terran/factory", ("w0",)),  # 150 minerals + 100 gas
        _intent("build", "terran/refinery", ("w1",)),  # 75 minerals, no gas
        _intent("build", "terran/supply_depot", ("w2",)),  # 100 minerals, fits the rest
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert _accepted_types(accepted) == ["terran/refinery", "terran/supply_depot"]
    total = 75 + 100
    assert total <= 200


def test_same_execution_ref_can_only_fund_one_action() -> None:
    gs = _terran_state(minerals=1000)
    candidates = [
        _intent("build", "terran/supply_depot", ("w0",)),
        _intent("build", "terran/supply_depot", ("w0",)),
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert len(accepted) == 1
    assert len({ref for intent in accepted for ref in intent.unit_refs}) == 1


def test_rejected_candidate_does_not_claim_its_worker_or_budget() -> None:
    gs = _terran_state(minerals=500, gas=0)
    candidates = [
        _intent("build", "terran/factory", ("w0",)),  # rejected: needs 100 gas
        _intent("build", "terran/supply_depot", ("w0",)),  # same worker, must still work
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert _accepted_types(accepted) == ["terran/supply_depot"]


def test_train_supply_is_charged_once_per_order() -> None:
    # One zergling order is a pair costing 1 supply (T10), and only 1 supply is free.
    gs = state(
        race="zerg",
        minerals=500,
        gas=0,
        used=9,
        cap=10,
        units=[],
        buildings=[building("h1", "zerg/hatchery"), building("h2", "zerg/hatchery")],
    )
    candidates = [
        _intent("train", "zerg/zergling", ("h1",)),
        _intent("train", "zerg/zergling", ("h2",)),
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert len(accepted) == 1
    assert all(intent.type_ref == "zerg/zergling" for intent in accepted)


def test_unknown_cost_is_rejected_instead_of_treated_as_free() -> None:
    gs = _terran_state(minerals=1000, gas=1000)
    candidates = [
        _intent("build", "terran/does_not_exist", ("w0",)),
        _intent("train", "terran/auto_turret", ("bar",)),  # catalog supply_cost is null
        _intent("research", "terran/not_an_upgrade", ("bar",)),
    ]
    assert select_macro_intents(gs, CATALOG, candidates) == []


def test_unknown_kind_and_unknown_ability_are_rejected() -> None:
    gs = _terran_state(minerals=0, gas=0)
    candidates = [
        _intent("cancel", None, ("w0",)),
        _intent("move", None, ("w0",), target=None),
        _intent("use_ability", None, ("w0",), target="ref", params={"ability": "MAGIC_TRICK"}),
    ]
    assert select_macro_intents(gs, CATALOG, candidates) == []


def test_gas_harvest_is_zero_cost_but_still_claims_its_worker() -> None:
    gs = _terran_state(minerals=1000, gas=0, buildings=[building("cc", "terran/command_center")])
    candidates = [
        _intent("use_ability", None, ("w0",), target="refinery-ref", params={"ability": "HARVEST_GATHER"}),
        _intent("build", "terran/supply_depot", ("w0",)),  # same worker: claimed
        _intent("build", "terran/supply_depot", ("w1",)),  # different worker: fits
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert [intent.kind for intent in accepted] == ["use_ability", "build"]
    assert accepted[1].unit_refs == ("w1",)


def test_building_morphs_are_budgeted_without_pre_spending_unobserved_supply() -> None:
    # cap == used: no free supply, yet lair/hive/extractor morphs must still be allowed
    # (they do not add supply; the conservative model records 0 new supply).
    gs = state(
        race="zerg",
        minerals=200,
        gas=100,
        used=10,
        cap=10,
        units=[unit("z1", "zerg/zergling")],
        buildings=[building("h", "zerg/hatchery")],
    )
    candidates = [
        _intent("morph", "zerg/lair", ("h",)),  # 150/100: accepted, supply 0
        _intent("morph", "zerg/baneling", ("z1",)),  # unit morph: out of scope, rejected
        _intent("morph", "zerg/unknown_form", ("h",)),  # unknown type: rejected
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert _accepted_types(accepted) == ["zerg/lair"]


def test_execution_ref_must_be_ours_and_ready_building() -> None:
    gs = state(
        t=0,
        minerals=1000,
        gas=1000,
        used=10,
        cap=40,
        units=[unit("w0", "terran/scv")],
        buildings=[
            building("cc", "terran/command_center"),
            building("bar", "terran/barracks"),
            building("unready", "terran/barracks", progress=0.5),
            building("enemy", "terran/barracks", owner=1),
        ],
    )
    candidates = [
        _intent("train", "terran/marine", ("enemy",)),
        _intent("train", "terran/marine", ("unready",)),
        _intent("train", "terran/marine", ("bar",)),
        _intent("train", "terran/marine", ("ghost-ref",)),
        _intent("build", "terran/supply_depot", ("w0", "w0")),  # two refs: rejected
    ]
    accepted = select_macro_intents(gs, CATALOG, candidates)
    assert accepted == [candidates[2]]


def test_output_budget_and_refs_are_consistent_and_input_is_unchanged() -> None:
    gs = _terran_state(minerals=300, gas=100)
    candidates = [
        _intent("build", "terran/supply_depot", ("w0",)),
        _intent("build", "terran/factory", ("w1",)),
        _intent("research", "terran/stimpack", ("bar",)),
        _intent("train", "terran/marine", ("bar",)),
        _intent("build", "terran/refinery", ("w2",)),
    ]
    before_state = (
        gs.players[0].minerals,
        gs.players[0].vespene,
        gs.players[0].supply_used,
        gs.players[0].supply_cap,
        tuple((u.unit_ref, u.hp, u.pos) for u in gs.units),
        tuple((b.building_ref, b.progress, tuple(b.production.get("queue", ()))) for b in gs.buildings),
    )
    before_candidates = list(candidates)

    accepted = select_macro_intents(gs, CATALOG, candidates)
    again = select_macro_intents(gs, CATALOG, candidates)

    assert _accepted_types(accepted) == _accepted_types(again)
    assert accepted == again, "the budgeter must be deterministic"
    assert candidates == before_candidates, "input candidates must not be mutated"
    assert all(any(item is same for same in candidates) for item in accepted)
    assert (
        gs.players[0].minerals,
        gs.players[0].vespene,
        gs.players[0].supply_used,
        gs.players[0].supply_cap,
        tuple((u.unit_ref, u.hp, u.pos) for u in gs.units),
        tuple((b.building_ref, b.progress, tuple(b.production.get("queue", ()))) for b in gs.buildings),
    ) == before_state

    minerals = sum(int(CATALOG.resolve(str(i.type_ref)).costs.get("minerals", 0)) for i in accepted if i.type_ref)
    vespene = sum(int(CATALOG.resolve(str(i.type_ref)).costs.get("vespene", 0)) for i in accepted if i.type_ref)
    refs = [ref for intent in accepted for ref in intent.unit_refs]
    assert minerals <= 300
    assert vespene <= 100
    assert len(refs) == len(set(refs))
