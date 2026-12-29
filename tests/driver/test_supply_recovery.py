"""Supply recovery must pick a usable builder and fill holes in a bounded grid."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from sc2.position import Point2 as NativePoint

from game import Point2
from runtime.macro import MacroConfig, plan_macro
from tests.driver.test_supply_placement_guard import driver_fixture, run_build
from tests.support.repair_fixtures import CATALOG, building, raw, state, unit

OBSERVED = "builder_start_observed"
BLOCKED = "harvest_exit_obstructed"
BUSY = "construction_busy"


def proposed(workers, unavailable=frozenset()):
    gs = state(units=workers, buildings=[building("cc", "terran/command_center")], minerals=100, gas=0, used=14, cap=15)
    config = MacroConfig(
        worker_target=len(workers),
        army_target=0,
        gas_miners=0,
        production_building_target=0,
        unavailable_unit_refs=unavailable,
    )
    before = repr(gs)
    result = plan_macro(gs, CATALOG, config)
    assert repr(gs) == before
    return result


def worker(ref, flags=(), idle=False):
    return replace(
        unit(ref, "terran/scv", orders=() if idle else ({"ability": "HARVEST_GATHER"},)), flags=frozenset(flags)
    )


@pytest.mark.parametrize("reason", [BLOCKED, BUSY])
def test_obstructed_first_builder_is_not_repeatedly_selected(reason):
    intents = proposed([worker("10", [OBSERVED, reason], idle=True), worker("12", [OBSERVED])])
    depot = [i for i in intents if i.type_ref == "terran/supply_depot"]
    assert len(depot) == 1 and depot[0].unit_refs == ("12",)
    assert not any(i.type_ref == "terran/scv" for i in intents), "blocked workers still count as real workers"
    assert len({r for i in intents for r in i.unit_refs}) == sum(len(i.unit_refs) for i in intents)


def test_all_obstructed_workers_wait_without_freeing_money_or_inventing_workers():
    result = proposed([worker("10", [OBSERVED, BLOCKED]), worker("12", [OBSERVED, BUSY])])
    assert not any(i.type_ref in {"terran/supply_depot", "terran/scv"} for i in result)


def test_a_clear_but_player_leased_worker_cannot_replace_a_blocked_one():
    result = proposed([worker("10", [OBSERVED, BLOCKED]), worker("12", [OBSERVED])], frozenset({"12"}))
    assert not any(i.kind == "build" and i.type_ref == "terran/supply_depot" for i in result)


def test_observed_builder_selection_does_not_follow_incidental_unit_order():
    workers = [worker("20", [OBSERVED]), worker("12", [OBSERVED])]
    a = proposed(workers)
    b = proposed(list(reversed(workers)))
    assert a == b and next(i for i in a if i.type_ref == "terran/supply_depot").unit_refs == ("12",)


def observer():
    import driver.builder_observation as observation

    return observation.with_builder_flags


CASES = json.loads((Path(__file__).parents[1] / "fixtures/native_depot_clearance.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda x: x["name"])
def test_recorded_harvest_occupancy_becomes_a_current_read_only_flag(case):
    w = case["builder"]
    selected = SimpleNamespace(
        tag=w["tag"], position=NativePoint(w["pos"]), radius=w["radius"], is_collecting=True, is_constructing_scv=False
    )
    groups = {"unit": [selected], "structure": [], "resource": []}
    for v in case["nearby"]:
        if v["tag"] != w["tag"]:
            groups[v["group"]].append(
                SimpleNamespace(tag=v["tag"], position=NativePoint(v["pos"]), radius=v["radius"], is_flying=False)
            )
    bot = SimpleNamespace(units=groups["unit"], structures=groups["structure"], mineral_field=groups["resource"])
    original = raw(state(units=[replace(worker(str(w["tag"])), pos=Point2(*w["pos"]))]))
    result = observer()(bot, original)
    assert BLOCKED in result.units[0].flags and OBSERVED in result.units[0].flags
    assert replace(result.units[0], flags=original.units[0].flags) == original.units[0]
    assert original.units[0].flags == frozenset()
    assert result.players == original.players
    assert result.players[0] is original.players[0]


@pytest.mark.parametrize("flying", [False, True])
def test_flying_overlap_is_not_a_ground_obstruction(flying):
    w = SimpleNamespace(
        tag=10, position=NativePoint((0, 0)), radius=0.375, is_collecting=True, is_constructing_scv=False
    )
    b = SimpleNamespace(tag=99, position=NativePoint((0, 0)), radius=1.25, is_flying=flying)
    bot = SimpleNamespace(units=[w], structures=[b])
    result = observer()(bot, raw(state(units=[worker("10")])))
    assert (BLOCKED in result.units[0].flags) is (not flying)


def test_movement_refreshes_flags_and_construction_workers_are_excluded():
    w = SimpleNamespace(
        tag=10, position=NativePoint((0, 0)), radius=0.375, is_collecting=True, is_constructing_scv=False
    )
    bot = SimpleNamespace(units=[w], structures=[SimpleNamespace(tag=99, position=NativePoint((0, 0)), radius=1.25)])
    original = raw(state(units=[worker("10")]))
    blocked = observer()(bot, original)
    w.position = NativePoint((5, 0))
    clear = observer()(bot, replace(blocked, units=(replace(blocked.units[0], pos=Point2(5, 0)),)))
    assert BLOCKED not in clear.units[0].flags and OBSERVED in clear.units[0].flags
    w.is_constructing_scv = True
    busy = observer()(bot, clear)
    assert BUSY in busy.units[0].flags


def test_infill_finds_a_reachable_integer_site_missed_by_the_coarse_parity():
    fake, issued, errors = driver_fixture()
    target = NativePoint((147, 38))
    checked = []

    async def placement(kind, points):
        checked.extend(points)
        return [p == target for p in points]

    fake.can_place = placement
    run_build(fake)
    assert issued and issued[0][1] == target and not errors
    assert fake._depot_placement._issued[12]["search_stage"] == "infill"
    assert len(checked) == len(set(checked)) == 289
    assert max(p.x for p in checked) - min(p.x for p in checked) == 16
    assert max(p.y for p in checked) - min(p.y for p in checked) == 16


def test_infill_does_not_use_unreachable_sites_or_move_other_units():
    fake, issued, errors = driver_fixture()
    blocked, clear = NativePoint((147, 38)), NativePoint((149, 38))

    async def placement(kind, points):
        return [p in (blocked, clear) for p in points]

    async def paths(pairs):
        return [0.0 if p == blocked else 4.0 for w, p in pairs]

    fake.can_place = placement
    fake.client.query_pathings = paths
    run_build(fake)
    assert issued and issued[0][1] == clear and not errors


def test_no_legal_site_stays_bounded_and_does_not_guess():
    fake, issued, errors = driver_fixture(False, False)
    counts = []

    async def placement(kind, points):
        counts.append(len(points))
        return [False] * len(points)

    fake.can_place = placement
    for t in (1, 2, 7, 8, 18, 100):
        fake.time = t
        run_build(fake)
    assert not issued and len(errors) == 3
    assert counts == [81, 208] * 3
