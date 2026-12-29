"""Exercise the real driver method: an invalid/unreachable site must not be issued."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sc2.ids.unit_typeid import UnitTypeId
from sc2.position import Point2 as NativePoint

from driver import CommandPolicy, real_game_port
from game import Point2
from game.events import Intent


def driver_fixture(placeable=True, reachable=True):
    issued, errors = [], []
    worker = SimpleNamespace(
        tag=12, position=NativePoint((145, 35)), build=lambda kind, target: issued.append((kind, target))
    )

    async def can_place(kind, positions):
        return [placeable for _ in positions]

    async def query_pathings(pairs):
        return [3.0 if reachable else 0.0 for _ in pairs]

    guard_type = getattr(real_game_port, "DepotPlacementGuard", lambda: None)
    fake = SimpleNamespace(
        units=[worker],
        structures=[],
        time=1,
        policy=CommandPolicy.load(),
        catalog=SimpleNamespace(
            resolve=lambda ref: SimpleNamespace(is_addon=False, production_ability="TERRANBUILD_SUPPLYDEPOT")
        ),
        _unit_type_id=lambda ref: UnitTypeId.SUPPLYDEPOT,
        find_placement=AsyncMock(return_value=NativePoint((145.5, 36.5)) if placeable else None),
        can_place=can_place,
        client=SimpleNamespace(query_pathings=query_pathings),
        _report_apply_error=lambda intent, reason: errors.append(reason),
        _depot_placement=guard_type(),
    )
    return fake, issued, errors


@pytest.mark.parametrize("placeable,reachable", [(False, True), (True, False), (True, True)])
def test_real_driver_only_issues_placeable_reachable_depot(placeable, reachable):
    fake, issued, errors = driver_fixture(placeable, reachable)
    intent = Intent(kind="build", type_ref="terran/supply_depot", unit_refs=("12",), target=Point2(145.5, 36.5))
    bot_type = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))
    asyncio.run(bot_type._apply_intent(fake, intent))
    assert bool(issued) is (placeable and reachable)
    assert bool(errors) is not (placeable and reachable)


def run_build(fake):
    intent = Intent(kind="build", type_ref="terran/supply_depot", unit_refs=("12",), target=Point2(145.5, 36.5))
    bot_type = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))
    asyncio.run(bot_type._apply_intent(fake, intent))


def test_unchanged_unreachable_attempts_stop_after_three_until_position_changes():
    fake, issued, errors = driver_fixture(False, True)
    for t in (1, 2, 7, 8, 18, 100):
        fake.time = t
        run_build(fake)
    assert not issued
    assert len(errors) == 3
    fake.units[0].position = NativePoint((140, 35))
    fake.time = 101
    run_build(fake)
    assert len(errors) == 4


def test_reachable_alternative_is_used_and_native_failure_retains_actual_context():
    fake, issued, errors = driver_fixture()
    requested = NativePoint((145.5, 36.5))
    near = NativePoint((146, 37))
    alternative = near.offset((2, 0))

    async def can_place(kind, positions):
        return [p in (near, alternative) for p in positions]

    async def pathing(pairs):
        return [0.0 if point == near else 4.0 for start, point in pairs]

    fake.can_place = can_place
    fake.client.query_pathings = pathing
    run_build(fake)
    assert len(issued) == 1 and issued[0][1] == alternative
    assert not errors
    feedback = fake._depot_placement.native_error(SimpleNamespace(ability_id=319, result=208, unit_tag=12), 2)
    context = feedback["depot_placement_context"]
    assert context["placement"] == [alternative.x, alternative.y]
    assert context["requested_target"] == [requested.x, requested.y]
    assert context["pathing_distance"] == 4.0
    assert context["issued_game_time"] == 1
    fake.time = 8
    run_build(fake)
    assert len(issued) == 1, "failed point is excluded rather than blindly reissued"
    assert len(errors) == 1
    assert context["issued_game_time"] == 1, "old diagnostic output is a snapshot"


@pytest.mark.parametrize("distance", [None, False, True, -1, float("nan"), float("inf")])
def test_unknown_or_invalid_pathing_does_not_issue_a_build(distance):
    fake, issued, errors = driver_fixture()

    async def pathing(pairs):
        return [distance for pair in pairs]

    fake.client.query_pathings = pathing
    run_build(fake)
    assert not issued and errors


def test_path_query_exception_is_reported_without_fallback_order():
    fake, issued, errors = driver_fixture()
    fake.client.query_pathings = AsyncMock(side_effect=RuntimeError("query failed"))
    run_build(fake)
    assert not issued and any("query failed" in error for error in errors)


def test_stale_or_other_action_error_does_not_claim_a_depot_context():
    fake, issued, errors = driver_fixture()
    run_build(fake)
    assert issued and not errors
    assert fake._depot_placement.native_error(SimpleNamespace(ability_id=16, result=208, unit_tag=12), 2) == {}
    assert fake._depot_placement.native_error(SimpleNamespace(ability_id=319, result=208, unit_tag=13), 2) == {
        "depot_placement_context": None
    }
    assert fake._depot_placement.native_error(SimpleNamespace(ability_id=319, result=208, unit_tag=12), 32) == {
        "depot_placement_context": None
    }


def test_query_work_is_bounded_by_one_placement_and_one_pathing_batch():
    fake, issued, errors = driver_fixture()
    calls = []

    async def can_place(kind, points):
        calls.append(("placement", len(points)))
        return [True] * len(points)

    async def pathing(pairs):
        calls.append(("pathing", len(pairs)))
        return [4.0] * len(pairs)

    fake.can_place = can_place
    fake.client.query_pathings = pathing
    run_build(fake)
    assert issued and not errors
    assert len(calls) == 2 and calls[0] == ("placement", 81)
    assert calls[1][0] == "pathing" and 0 < calls[1][1] <= 81


def test_point_path_does_not_substitute_for_the_actual_worker_body():
    fake, issued, errors = driver_fixture()
    worker = fake.units[0]

    async def pathing(pairs):
        return [0.0 if start is worker else 5.0 for start, point in pairs]

    fake.client.query_pathings = pathing
    run_build(fake)
    assert not issued, "a point path may be open while the actual worker is blocked"
    assert errors


def test_stationary_native_failure_budget_survives_unrelated_building_changes():
    fake, issued, errors = driver_fixture()
    worker = fake.units[0]
    for t in (1, 10, 20):
        fake.time = t
        run_build(fake)
        fake._depot_placement.native_error(SimpleNamespace(ability_id=319, result=208, unit_tag=12), t + 0.2)
        fake.structures.append(SimpleNamespace(tag=100 + len(fake.structures)))
    assert len(issued) == 3
    fake.time = 100
    run_build(fake)
    assert len(issued) == 3, "a stationary worker gets at most three native reach failures"
    worker.position = NativePoint((140, 35))
    fake.time = 101
    run_build(fake)
    assert len(issued) == 4, "actual worker movement permits a fresh attempt"


@pytest.mark.parametrize(
    "reason,reachable,expected", [("macro", True, True), ("macro", False, False), ("user_macro", True, False)]
)
@pytest.mark.parametrize("offset", [(10, 0), (9, 1)])
def test_dense_base_uses_a_bounded_outer_ring_only_for_automatic_supply(reason, reachable, expected, offset):
    fake, issued, errors = driver_fixture(reachable=reachable)
    origin = NativePoint((145, 35))
    alternate = origin.offset(offset)
    checked = []

    async def can_place(kind, points):
        checked.extend(points)
        return [p == alternate for p in points]

    fake.can_place = can_place
    intent = Intent(
        kind="build", type_ref="terran/supply_depot", unit_refs=("12",), target=Point2(145, 35), reason=reason
    )
    bot_type = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))
    asyncio.run(bot_type._apply_intent(fake, intent))
    assert bool(issued) == expected and bool(errors) != expected
    if expected:
        assert issued[0][1] == alternate
    assert all(p.distance_to(origin) <= 12 for p in checked)
    if reason != "macro":
        assert alternate not in checked


def test_automatic_depot_protects_unoccupied_factory_pad():
    fake, issued, errors = driver_fixture()
    fake.structures = [
        SimpleNamespace(tag=212, type_id=UnitTypeId.FACTORY, position=NativePoint((142.5, 35.5)), radius=1.5)
    ]
    pad = NativePoint((145, 35))
    choice = NativePoint((150, 35))

    async def eligible(kind, points):
        assert pad not in points
        return [p == choice for p in points]

    fake.can_place = eligible
    intent = Intent(
        kind="build", type_ref="terran/supply_depot", unit_refs=("12",), target=Point2(145, 35), reason="macro"
    )
    driver = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))
    asyncio.run(driver._apply_intent(fake, intent))
    assert not errors and issued[0][1] == choice
