"""Automatic workers and explicit selected-unit orders keep separate ownership."""

from dataclasses import replace

from game import Point2
from runtime.macro import MacroConfig, plan_macro
from tests.core.test_audit_pending import feed, pipeline
from tests.support.repair_fixtures import CATALOG, building, state, unit


def test_auto_gas_does_not_take_a_construction_worker():
    workers = [
        replace(
            unit("builder", "terran/scv", orders=({"ability": "TERRANBUILD_BARRACKS"},)),
            flags=frozenset({"construction_busy"}),
        ),
        unit("miner", "terran/scv", orders=({"ability": "HARVEST_GATHER"},)),
    ]
    refinery = replace(building("gas", "terran/refinery"), assigned_harvesters=0, ideal_harvesters=3)
    world = state(t=50, units=workers, buildings=[building("h", "terran/command_center"), refinery])
    intents = plan_macro(world, CATALOG, MacroConfig(min_workers_for_production=0))
    assert any("miner" in i.unit_refs for i in intents)
    assert all("builder" not in i.unit_refs for i in intents)


def test_automatic_build_does_not_override_move_or_repair_orders():
    workers = [
        unit("moving", "terran/scv", orders=({"ability": "MOVE"},)),
        unit("repairing", "terran/scv", orders=({"ability": "EFFECT_REPAIR"},)),
    ]
    world = state(t=50, units=workers, buildings=[building("h", "terran/command_center")])
    intents = plan_macro(world, CATALOG, MacroConfig(min_workers_for_production=0))
    assert all(not set(i.unit_refs) & {"moving", "repairing"} for i in intents)


def test_scout_is_user_leased_until_its_order_finishes():
    world = state(t=1, units=[unit("w", "terran/scv")], buildings=[building("h", "terran/command_center")])
    p, port = pipeline(world)
    port.map_geometry = {"start_locations": [{"x": 90, "y": 90}]}
    assert p.scout_now()["ok"]
    assert "w" in p.pool.user_leased
    moving = replace(
        world, units=(unit("w", "terran/scv", orders=({"ability": "MOVE", "target_point": {"x": 90, "y": 90}},)),)
    )
    feed(p, moving, 20)
    assert "w" in p.pool.user_leased
    feed(p, world, 21)
    feed(p, world, 30)
    assert "w" in p.pool.free and "w" not in p.pool.user_leased


def test_direct_order_removes_only_selected_unit_from_flow_and_allows_new_user_order():
    world = state(t=1, units=[unit("a"), unit("b")])
    p, port = pipeline(world)
    p.groups.create_group("g", {"terran/marine": {"min": 1, "target": 2, "max": 2}}, list(world.units))
    p.groups.attach_strategy("g", "owner")
    assert p.submit_direct_command(["a"], "move", Point2(40, 40))["ok"]
    assert "a" in p.pool.user_leased
    assert [u.unit_ref for u in p.pool.group_units("g")] == ["b"]
    assert p._takeover.origins()["a"] == "g"
    assert p.submit_direct_command(["a"], "attack", Point2(60, 60))["ok"]
    assert port.submitted[-1].target == Point2(60, 60)


def test_initial_strategy_attack_does_not_user_lease_the_whole_army():
    world = state(t=1, units=[unit("a")], buildings=[building("h", "terran/command_center")])
    p, port = pipeline(world)
    port.map_geometry = {"start_locations": [{"x": 90, "y": 90}]}
    assert p.attack_move_now()["ok"]
    assert "a" not in p.pool.user_leased
