"""T18A: an over-cap snapshot must still allow zero-supply recovery actions."""

import pytest

from game.events import Intent
from runtime.macro_budget import select_macro_intents
from tests.support.repair_fixtures import CATALOG, building, state, unit


def _case(name: str, used: int):
    if name == "depot":
        gs = state(minerals=1000, gas=1000, used=used, cap=14, units=[unit("w", "terran/scv")])
        candidate = Intent("build", "terran/supply_depot", unit_refs=("w",))
    elif name == "pylon":
        gs = state(race="protoss", minerals=1000, gas=1000, used=used, cap=14, units=[unit("w", "protoss/probe")])
        candidate = Intent("build", "protoss/pylon", unit_refs=("w",))
    elif name == "overlord":
        gs = state(race="zerg", minerals=1000, gas=1000, used=used, cap=14, buildings=[building("h", "zerg/hatchery")])
        candidate = Intent("train", "zerg/overlord", unit_refs=("h",))
    elif name == "research":
        gs = state(minerals=1000, gas=1000, used=used, cap=14, buildings=[building("bar", "terran/barracks")])
        candidate = Intent("research", "terran/stimpack", unit_refs=("bar",))
    elif name in {"lair", "hive"}:
        source = "zerg/hatchery" if name == "lair" else "zerg/lair"
        gs = state(race="zerg", minerals=1000, gas=1000, used=used, cap=14, buildings=[building("h", source)])
        candidate = Intent("morph", "zerg/" + name, unit_refs=("h",))
    elif name == "extractor":
        gs = state(
            race="zerg",
            minerals=1000,
            gas=1000,
            used=used,
            cap=14,
            units=[unit("w", "zerg/drone"), unit("geyser", "neutral/vespene_geyser", owner=-1)],
        )
        candidate = Intent("morph", "zerg/extractor", unit_refs=("w",), target="geyser")
    elif name == "harvest":
        gs = state(
            minerals=0,
            gas=0,
            used=used,
            cap=14,
            units=[unit("w", "terran/scv")],
            buildings=[building("ref", "terran/refinery")],
        )
        candidate = Intent("use_ability", unit_refs=("w",), target="ref", params={"ability": "HARVEST_GATHER"})
    else:
        raise AssertionError(name)
    return gs, candidate


@pytest.mark.parametrize("used", [14, 16], ids=["at-cap", "over-cap"])
@pytest.mark.parametrize("name", ["depot", "pylon", "overlord", "research", "lair", "hive", "extractor", "harvest"])
def test_zero_supply_actions_are_allowed_at_or_above_cap(name, used):
    gs, candidate = _case(name, used)
    before_players = dict(gs.players)

    selected = select_macro_intents(gs, CATALOG, [candidate])

    assert selected == [candidate]
    assert selected[0] is candidate
    assert dict(gs.players) == before_players
    assert gs.players[0].supply_used == used
    assert gs.players[0].supply_cap == 14


@pytest.mark.parametrize("used", [14, 16], ids=["at-cap", "over-cap"])
@pytest.mark.parametrize("race", ["terran", "zerg"])
def test_positive_supply_training_stays_blocked(race, used):
    if race == "terran":
        producer, output = "terran/barracks", "terran/marine"
    else:
        producer, output = "zerg/hatchery", "zerg/zergling"
    gs = state(race=race, minerals=1000, gas=1000, used=used, cap=14, buildings=[building("p", producer)])

    assert select_macro_intents(gs, CATALOG, [Intent("train", output, unit_refs=("p",))]) == []
    assert (gs.players[0].supply_used, gs.players[0].supply_cap) == (used, 14)


@pytest.mark.parametrize("race", ["terran", "zerg"])
def test_supply_provider_does_not_credit_unobserved_capacity_in_same_batch(race):
    if race == "terran":
        gs = state(
            minerals=1000,
            gas=1000,
            used=16,
            cap=14,
            units=[unit("w", "terran/scv")],
            buildings=[building("p", "terran/barracks")],
        )
        provider = Intent("build", "terran/supply_depot", unit_refs=("w",))
        training = Intent("train", "terran/marine", unit_refs=("p",))
    else:
        gs = state(
            race="zerg",
            minerals=1000,
            gas=1000,
            used=16,
            cap=14,
            buildings=[building("h1", "zerg/hatchery"), building("h2", "zerg/hatchery")],
        )
        provider = Intent("train", "zerg/overlord", unit_refs=("h1",))
        training = Intent("train", "zerg/drone", unit_refs=("h2",))

    assert provider.unit_refs != training.unit_refs
    assert select_macro_intents(gs, CATALOG, [provider, training]) == [provider]
    assert (gs.players[0].supply_used, gs.players[0].supply_cap) == (16, 14)


def test_over_cap_does_not_bypass_money_ref_or_atomic_rejection_rules():
    gs = state(
        minerals=175,
        gas=0,
        used=16,
        cap=14,
        units=[unit(f"w{i}", "terran/scv") for i in range(4)],
        buildings=[building("ref", "terran/refinery"), building("bar", "terran/barracks")],
    )
    candidates = [
        Intent("build", "terran/factory", unit_refs=("w0",)),  # gas shortage must not claim w0
        Intent("build", "terran/supply_depot", unit_refs=("w0",)),
        Intent("build", "terran/refinery", unit_refs=("w0",)),  # already claimed
        Intent("build", "terran/refinery", unit_refs=("w1",)),
        Intent("build", "terran/refinery", unit_refs=("w2",)),  # money exhausted
        Intent("use_ability", unit_refs=("w3",), target="ref", params={"ability": "HARVEST_GATHER"}),
        Intent("train", "terran/marine", unit_refs=("bar",)),
    ]
    before_candidates = tuple(candidates)

    selected = select_macro_intents(gs, CATALOG, candidates)

    assert selected == [candidates[1], candidates[3], candidates[5]]
    refs = [ref for intent in selected for ref in intent.unit_refs]
    assert len(refs) == len(set(refs))
    assert sum(CATALOG.resolve(i.type_ref).costs["minerals"] for i in selected if i.type_ref) == 175
    assert sum(CATALOG.resolve(i.type_ref).costs["vespene"] for i in selected if i.type_ref) == 0
    assert tuple(candidates) == before_candidates
    assert (gs.players[0].minerals, gs.players[0].vespene) == (175, 0)
    assert (gs.players[0].supply_used, gs.players[0].supply_cap) == (16, 14)
    assert select_macro_intents(gs, CATALOG, candidates) == selected


def test_extractor_morph_does_not_credit_an_unobserved_worker_supply_refund():
    gs = state(
        race="zerg",
        minerals=1000,
        gas=1000,
        used=16,
        cap=14,
        units=[unit("w", "zerg/drone"), unit("geyser", "neutral/vespene_geyser", owner=-1)],
        buildings=[building("h", "zerg/hatchery")],
    )
    morph = Intent("morph", "zerg/extractor", unit_refs=("w",), target="geyser")
    training = Intent("train", "zerg/zergling", unit_refs=("h",))

    assert select_macro_intents(gs, CATALOG, [morph, training]) == [morph]
    assert (gs.players[0].supply_used, gs.players[0].supply_cap) == (16, 14)
