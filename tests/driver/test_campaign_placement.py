"""Exercise the expansion path with the real SC2 driver and blocked-site replies."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from sc2.ids.unit_typeid import UnitTypeId
from sc2.position import Point2 as NativePoint

from driver import real_game_port
from game import Point2
from game.events import Intent
from tests.driver.test_supply_placement_guard import driver_fixture


@pytest.mark.parametrize("placeable, distance", [(False, 12.0), (True, None), (True, 0.0), (True, 23.0)])
def test_expansion_requires_exact_site_and_ground_route(placeable, distance):
    bot, issued, errors = driver_fixture()
    bot.can_place_single = AsyncMock(return_value=placeable)
    bot.client.query_pathing = AsyncMock(return_value=distance)
    bot._unit_type_id = lambda ref: UnitTypeId.COMMANDCENTER
    intent = Intent(
        kind="build",
        type_ref="terran/command_center",
        unit_refs=("12",),
        target=Point2(128.5, 40.5),
        reason="campaign_expand",
    )
    driver = type(real_game_port._make_driver_bot(None, None, bot.catalog, bot.policy))
    asyncio.run(driver._apply_intent(bot, intent))
    point = NativePoint((128.5, 40.5))
    bot.can_place_single.assert_awaited_once_with(UnitTypeId.COMMANDCENTER, point)
    bot.find_placement.assert_not_awaited()
    if placeable:
        bot.client.query_pathing.assert_awaited_once_with(bot.units[0], point)
    if placeable and distance:
        assert issued == [(UnitTypeId.COMMANDCENTER, point)] and not errors
    else:
        assert not issued and errors == ["expansion site blocked or unreachable"]
