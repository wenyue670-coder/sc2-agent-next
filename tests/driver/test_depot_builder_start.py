"""An open destination does not authorize a builder embedded in a harvesting gap."""

import asyncio
import json
import math
from pathlib import Path
from types import SimpleNamespace

import pytest
from sc2.position import Point2 as NativePoint

from driver import real_game_port
from game import Point2
from game.events import Intent
from tests.driver.test_supply_placement_guard import driver_fixture

CASES = json.loads((Path(__file__).parents[1] / "fixtures/native_depot_clearance.json").read_text("utf-8"))


def run(fake, near, target):
    async def can_place(kind, points):
        return [point == target for point in points]

    fake.can_place = can_place
    intent = Intent(kind="build", type_ref="terran/supply_depot", unit_refs=("12",), target=Point2(*near))
    bot = type(real_game_port._make_driver_bot(None, None, fake.catalog, fake.policy))
    asyncio.run(bot._apply_intent(fake, intent))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["name"])
def test_recorded_occupied_builder_start_does_not_authorize_a_far_clear_site(case):
    fake, issued, errors = driver_fixture()
    worker = fake.units[0]
    worker.position = NativePoint(case["builder"]["pos"])
    worker.radius = case["builder"]["radius"]
    worker.is_collecting = any(o["ability"] in (3666, 3667) for o in case["builder"]["orders"])
    assert worker.is_collecting
    fixed = [u for u in case["nearby"] if u["group"] in {"resource", "structure"}]
    obstacle = min(
        fixed, key=lambda u: worker.position.distance_to(NativePoint(u["pos"])) - u["radius"] - worker.radius
    )
    assert worker.position.distance_to(NativePoint(obstacle["pos"])) - obstacle["radius"] - worker.radius < -1 / 32
    fake.structures = [
        SimpleNamespace(tag=obstacle["tag"], position=NativePoint(obstacle["pos"]), radius=obstacle["radius"])
    ]
    near = case["requested_target"]
    target = NativePoint((math.floor(near[0] + 0.5) + 8, math.floor(near[1] + 0.5) + 8))
    # Destination/pathing success here is a synthetic contrast; start occupancy is recorded.
    run(fake, near, target)
    assert not issued and errors, "wait for the existing movement instead of sending an impossible start"


def test_start_wait_is_bounded_and_existing_harvest_is_preserved_until_exit():
    fake, issued, errors = driver_fixture()
    worker = fake.units[0]
    worker.position = NativePoint((145, 35))
    worker.radius = 0.375
    worker.orders = ["existing-harvest-order"]
    worker.is_collecting = True
    fake.mineral_field = [SimpleNamespace(tag=99, position=NativePoint((145, 35)), radius=1.125)]
    target = NativePoint((152, 43))
    for time in (1, 2, 7, 8, 18, 100):
        fake.time = time
        run(fake, (145.5, 36.5), target)
    assert not issued and len(errors) == 3
    assert worker.orders == ["existing-harvest-order"]
    worker.position = NativePoint((149, 35))
    fake.time = 101
    run(fake, (145.5, 36.5), target)
    assert len(issued) == 1 and issued[0][1] == target
    assert fake._depot_placement._issued[12]["builder_start"]["clearance"] > 0


def test_touching_an_obstacle_without_embedding_is_allowed():
    fake, issued, errors = driver_fixture()
    worker = fake.units[0]
    worker.radius = 0.375
    worker.position = NativePoint((146.5, 35))
    fake.mineral_field = [SimpleNamespace(tag=99, position=NativePoint((145, 35)), radius=1.125)]
    run(fake, (145.5, 36.5), NativePoint((152, 43)))
    assert issued and not errors


@pytest.mark.parametrize("flying", [False, True])
def test_ground_overlap_defers_but_airborne_overlap_does_not(flying):
    fake, issued, errors = driver_fixture()
    fake.units[0].radius = 0.375
    fake.units[0].is_collecting = True
    fake.units.append(SimpleNamespace(tag=99, position=NativePoint((145.1, 35)), radius=0.375, is_flying=flying))
    run(fake, (145.5, 36.5), NativePoint((152, 43)))
    assert bool(issued) is flying
    assert bool(errors) is not flying


def test_idle_corner_contact_does_not_create_a_permanent_wait_for_a_missing_order():
    fake, issued, errors = driver_fixture()
    fake.units[0].position = NativePoint((145, 35))
    fake.units[0].is_collecting = False
    fake.structures = [SimpleNamespace(tag=99, position=NativePoint((145, 35)), radius=1.25)]
    run(fake, (145.5, 36.5), NativePoint((152, 43)))
    assert issued and not errors
