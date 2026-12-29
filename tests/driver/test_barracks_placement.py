"""Observed SC2 error sequence for campaign-1104 with synthetic worker and native replies."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sc2.ids.ability_id import AbilityId
from sc2.ids.unit_typeid import UnitTypeId
from sc2.position import Point2 as NativePoint

from driver import real_game_port
from driver.barracks_placement import BarracksPlacementGuard
from game import Point2
from game.events import Intent
from tests.driver.test_supply_placement_guard import driver_fixture


def rig():
    fake, issued, errors = driver_fixture()
    fake._unit_type_id = lambda ref: UnitTypeId.BARRACKS
    fake.catalog.resolve = lambda ref: SimpleNamespace(is_addon=False, production_ability="TERRANBUILD_BARRACKS")
    fake._barracks_placement = BarracksPlacementGuard()
    fake.apply_error_callback = errors.append
    fake.client.query_pathing = AsyncMock(return_value=6.0)
    bot = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))

    def build(now, reason="campaign_barracks"):
        fake.time = now
        intent = Intent(
            kind="build", type_ref="terran/barracks", reason=reason, unit_refs=("12",), target=Point2(145.5, 36.5)
        )
        asyncio.run(bot._apply_intent(fake, intent))

    def reject(now, tag=12, result=208):
        fake.time = now
        bot._report_action_error(
            fake, SimpleNamespace(unit_tag=tag, result=result, ability_id=AbilityId.TERRANBUILD_BARRACKS)
        )

    return fake, issued, errors, build, reject


def test_repeated_native_error_quarantines_resolved_point_not_requested_anchor():
    fake, issued, errors, build, reject = rig()
    fixed = NativePoint((143.5, 34.5))
    fake.find_placement.return_value = fixed
    build(197.32)
    reject(197.50)
    assert errors[0]["barracks_placement_context"]["placement"] == list(fixed)
    for t in (199.46, 201.61, 203.75, 205.89, 208.04, 210.18, 212.32, 214.46, 216.61, 218.75, 220.89):
        build(t)
    assert len(issued) == 1
    assert all(c.kwargs["addon_place"] for c in fake.find_placement.await_args_list)
    build(236.25)
    assert len(issued) == 2


@pytest.mark.parametrize("distance", [None, False, float("inf"), float("nan"), 0, -1])
def test_no_raw_fallback_for_inaccessible_sites(distance):
    fake, issued, errors, build, _ = rig()
    fake.client.query_pathing.return_value = distance
    build(2)
    assert not issued and "no reachable" in errors[-1]
    assert fake.client.query_pathing.await_count == 3
    build(3)
    assert fake.client.query_pathing.await_count == 3


def test_reachable_alternative_after_failure_and_unrelated_native_errors():
    fake, issued, errors, build, reject = rig()
    build(1)
    reject(1.1, tag=99)
    reject(1.2, result=1)
    assert not fake._barracks_placement.blocked
    reject(1.4)
    alt = NativePoint((149.5, 36.5))
    fake.find_placement.side_effect = [issued[0][1], alt]
    build(8)
    assert issued[-1][1] == alt
    reject(19)
    assert list(fake._barracks_placement.blocked) == [(145.5, 36.5)]


def test_manual_order_is_never_redirected_by_campaign_cooldown():
    fake, issued, errors, build, reject = rig()
    build(1)
    reject(1.2)
    build(2, reason="manual")
    assert len(issued) == 2 and not errors[-1].get("intent_id")
    assert "addon_place" not in fake.find_placement.await_args.kwargs


def test_new_manual_order_invalidates_pending_automatic_attribution():
    fake, issued, _, build, reject = rig()
    build(2)
    build(2.5, reason="manual")
    reject(2.6)
    assert len(issued) == 2 and not fake._barracks_placement.blocked


def anchor(x=145.5):
    return SimpleNamespace(position=NativePoint((x, 36.5)), is_ready=True, is_flying=False)


def test_overflow_search_reserves_addon_and_checks_path():
    fake, issued, errors, build, _ = rig()
    fake.find_placement.return_value = None
    fake.townhalls = [anchor()]
    fake.can_place = AsyncMock(wraps=fake.can_place)
    fake.client.query_pathings = AsyncMock(wraps=fake.client.query_pathings)
    build(10)
    assert len(issued) == 1 and not errors
    assert fake.can_place.await_args.args[0] == AbilityId.TERRANBUILD_SUPPLYDEPOT
    assert issued[0][1].offset((2.5, -0.5)) in fake.can_place.await_args.args[1]
    assert 0 < len(fake.client.query_pathings.await_args.args[0]) <= 28


@pytest.mark.parametrize("problem", ["socket", "host", "path"])
def test_exhausted_search_is_shared_across_workers_and_reopens_at_new_hall(problem):
    fake, issued, errors, build, _ = rig()
    fake.find_placement.return_value = None
    fake.townhalls = [anchor()]

    async def can_place(kind, positions):
        return [problem == "path" or problem == "socket" and kind == UnitTypeId.BARRACKS] * len(positions)

    async def paths(pairs):
        return [float("inf")] * len(pairs)

    fake.can_place = can_place
    fake.client.query_pathings = paths
    build(10)
    assert not issued and len(errors) == 1
    fake._barracks_placement.retry.clear()
    build(11)
    assert fake.find_placement.await_count == 3
    fake.townhalls.append(anchor(120.5))
    build(12)
    assert fake.find_placement.await_count == 6 and not issued and len(errors) == 2


def test_reserve_unoccupied_sockets_and_worker_paths():
    from driver.production_space import candidates, free_pad

    fake, *_ = rig()
    fake.structures = [SimpleNamespace(type_id=UnitTypeId.FACTORY, position=NativePoint((142.5, 36.5)))]
    assert not free_pad(fake, NativePoint((145.5, 36.5)), [])
    assert not free_pad(fake, NativePoint((132.5, 36.5)), [(130.5, 36.5)])
    fake.mineral_field = [anchor(153.5)]
    fake.enemy_units = [anchor(132.5)]
    sites = candidates(fake, anchor().position, {}, [], 0)
    assert sites and all(
        q.distance_to_point2(anchor(153.5).position) >= 4 and q.distance_to_point2(anchor(132.5).position) >= 12
        for q in sites
    )


def test_dense_depot_fallback_needs_reachable_ground_and_integer_footprint():
    from driver.depot_placement import DepotPlacementGuard

    fake, issued, errors = driver_fixture()
    fake.townhalls = [anchor(), anchor(115.5)]

    async def only_far(kind, positions):
        return [p.x < 123 for p in positions]

    fake.can_place = only_far
    near = anchor().position
    guard = DepotPlacementGuard()
    for t, reason in [(1, "manual"), (9, "macro")]:
        fake.time = t
        asyncio.run(guard.build(fake, fake.units[0], UnitTypeId.SUPPLYDEPOT, near, Intent(kind="build", reason=reason)))
    assert len(issued) == len(errors) == 1
    q = issued[0][1]
    assert q.x < 123 and q.x == int(q.x) and q.y == int(q.y) and guard._issued[12]["search_stage"] == "other_base"
