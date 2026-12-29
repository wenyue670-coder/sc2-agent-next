"""Failed native sites need room for both a depot and its construction worker."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from sc2.position import Point2 as NativePoint

from driver import real_game_port
from game import Point2
from game.events import Intent
from tests.driver.test_supply_placement_guard import driver_fixture, run_build

CASES = json.loads((Path(__file__).parents[1] / "fixtures/native_depot_clearance.json").read_text("utf-8"))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_failed_native_site_is_not_chosen_again_without_construction_space(case):
    fake, issued, errors = driver_fixture()
    worker = fake.units[0]
    worker.position = NativePoint(case["builder"]["pos"])
    worker.radius = case["builder"]["radius"]
    # Keep the existing real-driver command ref used by run_build.
    worker.tag = 12
    obstacles = [
        SimpleNamespace(tag=u["tag"], position=NativePoint(u["pos"]), radius=u["radius"]) for u in case["nearby"]
    ]
    fake.structures = [
        u for original, u in zip(case["nearby"], obstacles, strict=True) if original["group"] == "structure"
    ]
    fake.mineral_field = [
        u for original, u in zip(case["nearby"], obstacles, strict=True) if original["group"] == "resource"
    ]
    fake.units += [u for original, u in zip(case["nearby"], obstacles, strict=True) if original["group"] == "unit"]
    failed = NativePoint(case["placement"])

    async def can_place(kind, positions):
        return [point == failed for point in positions]

    fake.can_place = can_place
    near = case["requested_target"]
    intent = Intent(kind="build", type_ref="terran/supply_depot", unit_refs=("12",), target=Point2(*near))
    bot_type = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))
    asyncio.run(bot_type._apply_intent(fake, intent))
    assert not issued, "centre placement/pathing alone must not approve this cramped native failure"
    assert errors


@pytest.mark.parametrize("obstacle", ["mineral", "structure", "unit"])
def test_clear_alternative_is_selected_without_moving_any_obstacle(obstacle):
    fake, issued, errors = driver_fixture()
    fake.units[0].position = NativePoint((145, 35))
    fake.units[0].radius = 0.375
    cramped, clear = NativePoint((146, 37)), NativePoint((152, 43))
    blocker = SimpleNamespace(tag=99, position=cramped.offset((0.5, 0)), radius=1.25)
    if obstacle == "mineral":
        fake.mineral_field = [blocker]
    elif obstacle == "structure":
        fake.structures = [blocker]
    else:
        fake.units.append(blocker)

    async def can_place(kind, positions):
        return [p in (cramped, clear) for p in positions]

    fake.can_place = can_place
    run_build(fake)
    assert not errors and issued[0][1] == clear
    assert blocker.position == cramped.offset((0.5, 0)), "selection must not move other units"


def test_worker_inside_future_footprint_is_not_a_reachable_construction_edge():
    fake, issued, errors = driver_fixture()
    fake.units[0].position = NativePoint((146.1, 37.1))
    fake.units[0].radius = 0.375

    async def can_place(kind, positions):
        return [p == NativePoint((146, 37)) for p in positions]

    fake.can_place = can_place
    run_build(fake)
    assert not issued and errors


@pytest.mark.parametrize("group", ["units", "structures"])
def test_flying_units_do_not_obstruct_ground_construction(group):
    fake, issued, errors = driver_fixture()
    point = NativePoint((146, 37))
    getattr(fake, group).append(SimpleNamespace(tag=99, position=point, radius=20, is_flying=True))

    async def can_place(kind, positions):
        return [p == point for p in positions]

    fake.can_place = can_place
    run_build(fake)
    assert not errors and issued[0][1] == point
