"""A projection must start from the larvae the game actually has (ADR-0036).

Measured on a real match with tools/measure_mechanics.py: a zerg game opens with 3
larvae and holds at 3 while nothing consumes them. The projection used to assume zero,
which made it blind to the first few zerg units - pessimistic, not merely approximate,
and invisible because nothing said so.
"""

from __future__ import annotations

from game.catalog import GameCatalog
from game.coordinates import Point2
from game.state import GameState, PlayerState, UnitInstance
from mechanics import get_mechanics
from mechanics.zerg import LARVA_KEY, LARVA_PER_HATCHERY


def _unit(unit_ref: str, type_ref: str, owner: int = 0) -> UnitInstance:
    return UnitInstance(
        unit_ref=unit_ref,
        type_ref=type_ref,
        owner=owner,
        pos=Point2(10.0, 10.0),
        hp=40.0,
        hp_max=40.0,
    )


def _zerg_state(larva: int, hatcheries: int = 1) -> GameState:
    from game.coordinates import GridPos, Placement
    from game.state import BuildingInstance

    units = [_unit(f"d{i}", "zerg/drone") for i in range(8)]
    # The catalog has no larva entry, so the driver reports larvae as unknown/larva.
    units += [_unit(f"l{i}", "unknown/larva") for i in range(larva)]
    buildings = [
        BuildingInstance(
            building_ref=f"h{i}",
            type_ref="zerg/hatchery",
            owner=0,
            placement=Placement.explicit(GridPos(10 + i * 6, 10), 5),
            hp=1500.0,
            hp_max=1500.0,
            progress=1.0,
        )
        for i in range(hatcheries)
    ]
    return GameState(
        game_time=0.0,
        seq=0,
        tick=0,
        players={0: PlayerState(player_id=0, race="zerg", minerals=50, vespene=0, supply_used=8, supply_cap=14)},
        units=tuple(units),
        buildings=tuple(buildings),
        map_layers={},
    )


def test_larva_pool_is_seeded_from_the_snapshot() -> None:
    mechanics = get_mechanics("zerg")
    catalog = GameCatalog.load_all()
    seeded = mechanics.initial_production_resources(_zerg_state(larva=3), catalog)
    assert seeded[LARVA_KEY] == 3.0


def test_no_larvae_means_no_seeding_rather_than_a_zero_entry() -> None:
    mechanics = get_mechanics("zerg")
    catalog = GameCatalog.load_all()
    assert mechanics.initial_production_resources(_zerg_state(larva=0), catalog) == {}


def test_seeded_larvae_never_exceed_the_hatchery_cap() -> None:
    """A snapshot taken mid-inject can show more larvae than the steady-state cap."""
    mechanics = get_mechanics("zerg")
    catalog = GameCatalog.load_all()
    seeded = mechanics.initial_production_resources(_zerg_state(larva=9, hatcheries=1), catalog)
    assert seeded[LARVA_KEY] == float(LARVA_PER_HATCHERY)


def test_enemy_larvae_are_not_ours() -> None:
    mechanics = get_mechanics("zerg")
    catalog = GameCatalog.load_all()
    state = _zerg_state(larva=0)
    enemy = _unit("e1", "unknown/larva", owner=1)
    state = GameState(
        game_time=state.game_time,
        seq=state.seq,
        tick=state.tick,
        players=state.players,
        units=(*state.units, enemy),
        buildings=state.buildings,
        map_layers=state.map_layers,
    )
    assert mechanics.initial_production_resources(state, catalog) == {}


def test_other_races_seed_nothing() -> None:
    catalog = GameCatalog.load_all()
    for race in ("terran", "protoss"):
        assert get_mechanics(race).initial_production_resources(_zerg_state(larva=3), catalog) == {}
