"""The income model must reproduce what the real game actually did (ADR-0036).

These are not "the constants are what they are" tautologies: they check that the model
assembled from those constants lands near two long real-machine measurements taken with
tools/measure_mechanics.py, read from SC2's collected_minerals score.

    terran, 13 workers, 299s window -> 11.418 minerals/second total (0.915 each)
    zerg,   21 workers, 226s window -> 14.597 minerals/second total (0.859 each)

The tolerance is deliberately loose. The model has no saturation curve, so one constant
cannot match both points exactly; what it must not do is drift back to being off by a
quarter, which is what the previous 0.7 was.
"""

from __future__ import annotations

from game.catalog import GameCatalog
from game.coordinates import GridPos, Placement, Point2
from game.state import BuildingInstance, GameState, PlayerState, UnitInstance
from mechanics import get_mechanics

TERRAN_MEASURED_TOTAL = 11.418
ZERG_MEASURED_TOTAL = 14.597
# A single constant standing in for a real saturation curve cannot be exact. 10% is the
# promise, and it is chosen to be meaningful rather than comfortable: the measured model
# lands within 3%, while the old 0.7 misses by 20-23% and fails - see the guard below.
TOLERANCE = 0.10


def _state(race: str, worker_type: str, town_hall: str, workers: int) -> GameState:
    units = tuple(
        UnitInstance(
            unit_ref=f"w{i}",
            type_ref=worker_type,
            owner=0,
            pos=Point2(10.0, 10.0),
            hp=45.0,
            hp_max=45.0,
        )
        for i in range(workers)
    )
    buildings = (
        BuildingInstance(
            building_ref="th",
            type_ref=town_hall,
            owner=0,
            placement=Placement.explicit(GridPos(10, 10), 5),
            hp=1500.0,
            hp_max=1500.0,
            progress=1.0,
        ),
    )
    return GameState(
        game_time=0.0,
        seq=0,
        tick=0,
        players={0: PlayerState(player_id=0, race=race, minerals=50, vespene=0, supply_used=workers, supply_cap=30)},
        units=units,
        buildings=buildings,
        map_layers={},
    )


def _modelled_total(race: str, worker_type: str, town_hall: str, workers: int) -> float:
    mechanics = get_mechanics(race)
    catalog = GameCatalog.load_all()
    minerals, _vespene = mechanics.income_per_second(_state(race, worker_type, town_hall, workers), catalog)
    return minerals


def test_terran_income_matches_the_measured_match() -> None:
    modelled = _modelled_total("terran", "terran/scv", "terran/command_center", 13)
    assert abs(modelled - TERRAN_MEASURED_TOTAL) / TERRAN_MEASURED_TOTAL < TOLERANCE, (
        f"modelled {modelled:.2f}/s vs measured {TERRAN_MEASURED_TOTAL}/s"
    )


def test_zerg_income_matches_the_measured_match() -> None:
    """21 workers on one base is past the modelled 16-per-base cap, and that is the point:
    the cap is what keeps a single base from earning without limit."""
    modelled = _modelled_total("zerg", "zerg/drone", "zerg/hatchery", 21)
    assert abs(modelled - ZERG_MEASURED_TOTAL) / ZERG_MEASURED_TOTAL < TOLERANCE, (
        f"modelled {modelled:.2f}/s vs measured {ZERG_MEASURED_TOTAL}/s"
    )


def test_the_old_community_constant_would_now_fail_this_check() -> None:
    """Guards the guard: if 0.7 still passed, the two checks above would prove nothing.

    This is the assertion that caught a first draft of this file, where the tolerance was
    loose enough to accept the very constant the measurement had just disproved.
    """
    from mechanics import base

    for workers, measured in ((13, TERRAN_MEASURED_TOTAL), (16, ZERG_MEASURED_TOTAL)):
        old_total = workers * 0.7
        assert abs(old_total - measured) / measured > TOLERANCE, (
            f"tolerance {TOLERANCE} is too loose: the old 0.7 would still pass at {workers} workers"
        )
    assert base.MINERALS_PER_WORKER_PER_SECOND > 0.7


GAS_MEASURED_PER_WORKER = 0.905
GAS_TOLERANCE = 0.1


def test_gas_rate_matches_the_measured_match() -> None:
    """3 SCVs in a refinery beside the main, with SC2 confirming all three were inside.

    An earlier run measured 0.166 because the refinery sat on a geyser across the map;
    that number was rejected rather than adopted, and this asserts the one that replaced it.
    """
    from mechanics import base

    assert abs(base.VESPENE_PER_WORKER_PER_SECOND - GAS_MEASURED_PER_WORKER) < GAS_TOLERANCE, (
        base.VESPENE_PER_WORKER_PER_SECOND
    )


def test_the_old_gas_estimate_would_now_fail_this_check() -> None:
    """Guards the guard, same as for minerals: the old 0.63 must be outside the tolerance."""
    assert abs(0.63 - GAS_MEASURED_PER_WORKER) >= GAS_TOLERANCE


def test_a_geyser_holds_three_workers_as_the_game_reports() -> None:
    """ideal_harvesters came back as 3 in the measured match, matching the constant."""
    from mechanics import base

    assert base.VESPENE_WORKERS_PER_GEYSER == 3


def test_more_workers_than_the_base_can_hold_do_not_add_income() -> None:
    at_cap = _modelled_total("terran", "terran/scv", "terran/command_center", 16)
    over_cap = _modelled_total("terran", "terran/scv", "terran/command_center", 40)
    assert over_cap == at_cap
