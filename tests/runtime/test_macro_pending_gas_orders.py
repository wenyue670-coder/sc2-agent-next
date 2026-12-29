"""Do not automatically dispatch a second worker to an observed gas build order."""

from dataclasses import replace

import pytest

from game.events import Intent
from runtime.macro import MacroConfig, plan_macro, propose_macro
from runtime.macro_budget import select_auto_batch
from tests.support.repair_fixtures import CATALOG, building, state, unit

RACES = [
    ("terran", "terran/scv", "terran/command_center", "terran/refinery"),
    ("protoss", "protoss/probe", "protoss/nexus", "protoss/assimilator"),
    ("zerg", "zerg/drone", "zerg/hatchery", "zerg/extractor"),
]


def scene(race, worker, hall, *, orders=(), owner=0):
    return state(
        race=race,
        units=[
            unit("first", worker, owner=owner, orders=orders),
            unit("spare", worker),
            unit("101", "neutral/vespene_geyser", owner=-1),
        ],
        buildings=[building("hall", hall)],
    )


def config(race="terran"):
    return MacroConfig(
        race=race,
        worker_target=0,
        army_target=0,
        support_army_target=0,
        min_workers_for_production=0,
        production_building_target=0,
        gas_miners=0,
    )


@pytest.mark.parametrize("race,worker,hall,gas_type", RACES)
@pytest.mark.parametrize("target", [{"target": "101"}, {"target_tag": 101}, {"target": "101", "target_tag": None}])
def test_observed_own_gas_order_blocks_only_the_automatic_duplicate(race, worker, hall, gas_type, target):
    ability = CATALOG.resolve(gas_type).production_ability
    assert ability is not None
    order = {"ability": ability.lower(), **target}
    gs = scene(race, worker, hall, orders=(order,))
    cfg = config(race)
    assert any(i.type_ref == gas_type for i in propose_macro(gs, CATALOG, cfg))
    assert not any(i.type_ref == gas_type for i in plan_macro(gs, CATALOG, cfg))


def test_queued_gas_order_behind_another_build_still_blocks_duplicate():
    gs = scene(
        "terran",
        "terran/scv",
        "terran/command_center",
        orders=(
            {"ability": "TERRANBUILD_SUPPLYDEPOT", "target_point": {"x": 10, "y": 10}},
            {"ability": "TERRANBUILD_REFINERY", "target_tag": 101},
        ),
    )
    assert not any(i.type_ref == "terran/refinery" for i in plan_macro(gs, CATALOG, config()))


@pytest.mark.parametrize("owner", [1, -1])
def test_non_owned_order_does_not_suppress_our_gas(owner):
    gs = scene(
        "terran",
        "terran/scv",
        "terran/command_center",
        owner=owner,
        orders=({"ability": "TERRANBUILD_REFINERY", "target_tag": 101},),
    )
    assert any(i.type_ref == "terran/refinery" for i in plan_macro(gs, CATALOG, config()))


@pytest.mark.parametrize(
    "order",
    [
        {"ability": "TERRANBUILD_REFINERY", "target_tag": 202},
        {"ability": "TERRANBUILD_REFINERY", "target": "101", "target_tag": 202},
        {"ability": "HARVEST_GATHER", "target_tag": 101},
        {"ability": "TERRANBUILD_REFINERY"},
    ],
)
def test_different_target_or_ability_does_not_suppress_gas(order):
    gs = scene("terran", "terran/scv", "terran/command_center", orders=(order,))
    assert any(i.type_ref == "terran/refinery" for i in plan_macro(gs, CATALOG, config()))


def test_non_worker_with_matching_order_is_not_a_builder():
    gs = scene("terran", "terran/scv", "terran/command_center")
    gs = replace(
        gs,
        units=(
            *gs.units,
            unit("marine", "terran/marine", orders=({"ability": "TERRANBUILD_REFINERY", "target_tag": 101},)),
        ),
    )
    assert any(i.type_ref == "terran/refinery" for i in plan_macro(gs, CATALOG, config()))


def test_player_leased_builder_still_counts_as_observed_construction():
    gs = scene(
        "terran",
        "terran/scv",
        "terran/command_center",
        orders=({"ability": "TERRANBUILD_REFINERY", "target_tag": 101},),
    )
    cfg = replace(config(), unavailable_unit_refs=frozenset({"first"}))
    assert not any(i.type_ref == "terran/refinery" for i in plan_macro(gs, CATALOG, cfg))


def test_order_disappearing_restores_the_next_tick_candidate_without_hidden_state():
    gs = scene(
        "terran",
        "terran/scv",
        "terran/command_center",
        orders=({"ability": "TERRANBUILD_REFINERY", "target_tag": 101},),
    )
    before = repr(gs)
    assert not any(i.type_ref == "terran/refinery" for i in plan_macro(gs, CATALOG, config()))
    cleared = replace(gs, units=(replace(gs.units[0], orders=()), *gs.units[1:]))
    assert any(i.type_ref == "terran/refinery" for i in plan_macro(cleared, CATALOG, config()))
    assert repr(gs) == before


def test_pending_gas_rejected_before_budget_leaves_worker_and_money_for_supply():
    gs = scene(
        "terran",
        "terran/scv",
        "terran/command_center",
        orders=({"ability": "TERRANBUILD_REFINERY", "target_tag": 101},),
    )
    gs = replace(gs, players={0: replace(gs.players[0], minerals=100)})
    gas = Intent(kind="build", type_ref="terran/refinery", unit_refs=("spare",), target="101")
    supply = Intent(kind="build", type_ref="terran/supply_depot", unit_refs=("spare",))
    candidates = [gas, supply]
    assert select_auto_batch(gs, CATALOG, config(), candidates, frozenset()) == [supply]
    assert candidates == [gas, supply]
