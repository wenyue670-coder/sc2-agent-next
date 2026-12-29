"""T32G: a submitted build is explainable without whitelisting player builds."""

from __future__ import annotations

from dataclasses import replace

import pytest

from game import Point2
from game.catalog import TypeRegistry
from game.events import Intent
from runtime.user_takeover import POINT_TOLERANCE, UserTakeoverDetector
from tests.support.repair_fixtures import CATALOG

POINT = Point2(36.5, 141.5)


def _intent(type_ref="terran/supply_depot", *, ref="w", target=POINT, kind="build"):
    return Intent(kind=kind, type_ref=type_ref, unit_refs=(ref,), target=target)


def _order(ability="TERRANBUILD_SUPPLYDEPOT", *, point=(37.0, 142.0), tag=None):
    return {
        "ability": ability,
        "target_point": None if point is None else {"x": point[0], "y": point[1]},
        "target_tag": tag,
        "target": None if tag is None else str(tag),
    }


def _register(detector, intent):
    # Backward-compatible optional catalog; do not manufacture ability names from IDs.
    detector.register_intent(intent, catalog=CATALOG)


@pytest.mark.parametrize(
    "type_ref,ability",
    [
        ("terran/supply_depot", "TERRANBUILD_SUPPLYDEPOT"),
        ("terran/barracks", "TERRANBUILD_BARRACKS"),
        ("protoss/pylon", "PROTOSSBUILD_PYLON"),
        ("zerg/spawning_pool", "ZERGBUILD_SPAWNINGPOOL"),
    ],
)
def test_catalog_build_ability_and_persistent_observed_order(type_ref, ability):
    detector = UserTakeoverDetector()
    _register(detector, _intent(type_ref))
    for time in (0.0, 1.0, 18.0, 40.0):
        assert detector.check_unit("w", [_order(ability)], time) is False


@pytest.mark.parametrize(
    "type_ref,ability,kind",
    [
        ("terran/refinery", "TERRANBUILD_REFINERY", "build"),
        ("protoss/assimilator", "PROTOSSBUILD_ASSIMILATOR", "build"),
        ("zerg/extractor", "ZERGBUILD_EXTRACTOR", "morph"),
    ],
)
def test_catalog_geyser_build_matches_structured_tag_and_rejects_another(type_ref, ability, kind):
    detector = UserTakeoverDetector()
    _register(detector, _intent(type_ref, kind=kind, target="4323540993"))
    assert detector.check_unit("w", [_order(ability, point=None, tag=4323540993)], 0.0) is False
    assert detector.check_unit("w", [_order(ability, point=None, tag=4323540994)], 1.0) is True


@pytest.mark.parametrize("offset", [(2.5, -1.5), (2.0, -4.0), (8.0, 8.0)])
def test_build_placement_search_is_separate_from_move_tolerance(offset):
    detector = UserTakeoverDetector()
    _register(detector, _intent())
    point = (POINT.x + offset[0], POINT.y + offset[1])
    assert detector.check_unit("w", [_order(point=point)], 0.0) is False
    assert POINT_TOLERANCE == 2.5
    mover = UserTakeoverDetector()
    mover.register_intent(Intent(kind="move", unit_refs=("w",), target=POINT))
    assert mover.check_unit("w", [_order("MOVE", point=(POINT.x + 3.0, POINT.y))], 0.0) is True


@pytest.mark.parametrize(
    "type_ref,ability,offset,taken",
    [
        ("terran/supply_depot", "TERRANBUILD_SUPPLYDEPOT", 10.0, False),
        ("terran/supply_depot", "TERRANBUILD_SUPPLYDEPOT", 10.01, True),
        ("zerg/spawning_pool", "ZERGBUILD_SPAWNINGPOOL", 12.0, False),
        ("zerg/spawning_pool", "ZERGBUILD_SPAWNINGPOOL", 12.01, True),
    ],
)
def test_build_search_range_has_a_finite_race_specific_boundary(type_ref, ability, offset, taken):
    detector = UserTakeoverDetector()
    _register(detector, _intent(type_ref))
    assert detector.check_unit("w", [_order(ability, point=(POINT.x + offset, POINT.y))], 0.0) is taken


@pytest.mark.parametrize(
    "ability,point,ref",
    [
        ("TERRANBUILD_SUPPLYDEPOT", (POINT.x + 20.0, POINT.y), "w"),
        ("TERRANBUILD_BARRACKS", (POINT.x, POINT.y), "w"),
        ("MOVE", (POINT.x, POINT.y), "w"),
        ("STOP", None, "w"),
        ("TERRANBUILD_SUPPLYDEPOT", (POINT.x, POINT.y), "other"),
    ],
)
def test_player_changed_target_ability_or_executor_still_takes_over(ability, point, ref):
    detector = UserTakeoverDetector()
    _register(detector, _intent())
    assert detector.check_unit(ref, [_order(ability, point=point)], 1.0) is True


def test_unsubmitted_build_is_not_whitelisted():
    detector = UserTakeoverDetector()
    assert detector.check_unit("w", [_order()], 0.0) is True
    assert "TERRANBUILD_SUPPLYDEPOT" not in detector.auto_order_whitelist


def test_our_build_in_a_mixed_queue_does_not_hide_an_unexpected_move():
    detector = UserTakeoverDetector()
    _register(detector, _intent())
    orders = [_order(), _order("MOVE", point=(90.0, 90.0))]
    assert detector.check_unit("w", orders, 0.0) is True


@pytest.mark.parametrize("order", ["TERRANBUILD_SUPPLYDEPOT", _order(point=None)])
def test_build_requires_an_observed_structured_target(order):
    detector = UserTakeoverDetector()
    _register(detector, _intent())
    assert detector.check_unit("w", [order], 0.0) is True
    legacy = UserTakeoverDetector()
    legacy.register_intent(Intent(kind="move", unit_refs=("w",), target=POINT))
    assert legacy.check_unit("w", ["MOVE"], 0.0) is False


def test_non_geyser_build_with_unresolved_text_is_not_a_valid_target():
    detector = UserTakeoverDetector()
    _register(detector, _intent(target="unresolved-place"))
    observed = {"ability": "TERRANBUILD_SUPPLYDEPOT", "target": "unresolved-place"}
    assert detector.check_unit("w", [observed], 0.0) is True


@pytest.mark.parametrize(
    "type_ref,target", [("unknown/building", POINT), ("terran/marine", POINT), ("terran/supply_depot", None)]
)
def test_unknown_or_incomplete_build_cannot_mask_a_player_order(type_ref, target):
    detector = UserTakeoverDetector()
    _register(detector, _intent(type_ref, target=target))
    assert detector.check_unit("w", [_order()], 0.0) is True


def test_runtime_uses_catalog_production_ability_instead_of_a_second_mapping():
    entries = [
        replace(entry, production_ability="TEST_BUILD_ABILITY") if entry.id == "terran/supply_depot" else entry
        for entry in CATALOG.buildings
    ]
    catalog = replace(CATALOG, buildings=TypeRegistry(entries))
    detector = UserTakeoverDetector()
    detector.register_intent(_intent(), catalog=catalog)
    assert detector.check_unit("w", [_order("TEST_BUILD_ABILITY")], 0.0) is False
    assert detector.check_unit("w", [_order()], 0.0) is True


def test_unobserved_build_expires_under_existing_ttl():
    detector = UserTakeoverDetector(ttl_seconds=10.0)
    _register(detector, _intent())
    assert detector.check_unit("w", [], 0.0) is False
    assert detector.check_unit("w", [_order()], 11.0) is True


def test_observed_build_does_not_mask_a_later_player_build_after_idle_ttl():
    detector = UserTakeoverDetector(ttl_seconds=10.0)
    _register(detector, _intent())
    assert detector.check_unit("w", [_order()], 0.0) is False
    assert detector.check_unit("w", [_order()], 20.0) is False
    assert detector.check_unit("w", [], 31.0) is False
    assert detector.check_unit("w", [_order()], 32.0) is True


def test_retain_keeps_current_own_expectations_and_forgets_removed_ref():
    detector = UserTakeoverDetector()
    _register(detector, _intent())
    detector.retain({"w"})
    assert detector.check_unit("w", [_order()], 0.0) is False
    detector.retain(set())
    assert detector.check_unit("w", [_order()], 1.0) is True


def test_bounded_history_and_clear_are_preserved():
    detector = UserTakeoverDetector()
    for index in range(12):
        _register(detector, _intent(target=Point2(index * 50.0, 0.0)))
    assert len(detector._expected["w"]) <= 8
    detector.clear()
    assert detector.check_unit("w", [_order(point=(550.0, 0.0))], 0.0) is True
