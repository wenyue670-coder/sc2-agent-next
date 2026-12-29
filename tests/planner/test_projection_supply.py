"""B7: the projection must model the race's real supply provider, not catalog order.

Before this, ``keep_supply`` picked the first entry with ``supply_provided > 0``:
command_center for terran (400 minerals, 15 supply) and nexus for protoss; zerg returned
None (overlord is a unit), so its cap never grew.  It also ordered the same structure every
simulated second (10 depots in 60s) and painted the fabricated (0,0) placement on the map.
"""

from __future__ import annotations

from dataclasses import replace

from core.serialization import projection_payload
from game import GameCatalog, GameState, GridPos, Placement, Point2, UnitInstance
from game.state import BuildingInstance, PlayerState
from mechanics import get_mechanics
from planner import ProductionModule, ProductionSpec, simulate
from planner.projection import Projection
from planner.supply import supply_provider_for_race

CATALOG = GameCatalog.load_all()


def _building(ref: str, type_ref: str, progress: float = 1.0) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(30, 30), 5),
        hp=100.0,
        hp_max=100.0,
        progress=progress,
        production={},
    )


def _larva(ref: str) -> UnitInstance:
    return UnitInstance(unit_ref=ref, type_ref="larva", owner=0, pos=Point2(30.0, 30.0), hp=1.0, hp_max=1.0)


def _state(
    race: str,
    *,
    buildings: tuple[BuildingInstance, ...] = (),
    units: tuple[UnitInstance, ...] = (),
    supply_used: int = 15,
    supply_cap: int = 15,
    minerals: int = 500,
) -> GameState:
    return GameState(
        seq=1,
        game_time=0.0,
        tick=0,
        players={
            0: PlayerState(
                player_id=0,
                race=race,
                minerals=minerals,
                vespene=0,
                supply_used=supply_used,
                supply_cap=supply_cap,
            )
        },
        units=units,
        buildings=buildings,
        map_layers={},
    )


def _keep_supply(race: str, state: GameState, horizon: float) -> Projection:
    spec = ProductionSpec(modules=[ProductionModule(instance_id="i", module_ref="live", params={"keep_supply": 2})])
    return simulate(state, spec, get_mechanics(race), horizon=horizon, catalog=CATALOG)


def test_supply_provider_uses_roles_and_race() -> None:
    assert supply_provider_for_race(CATALOG, "terran") == ("structure", "terran/supply_depot")
    assert supply_provider_for_race(CATALOG, "protoss") == ("structure", "protoss/pylon")
    assert supply_provider_for_race(CATALOG, "zerg") == ("unit", "zerg/overlord")


def test_terran_projection_builds_a_depot_not_a_command_center() -> None:
    state = _state("terran", buildings=(_building("cc", "terran/command_center"),))
    projection = _keep_supply("terran", state, horizon=60.0)
    started = [event for event in projection.events if event.kind == "build_started"]
    assert [event.payload["type_ref"] for event in started] == ["terran/supply_depot"], started
    assert all(event.payload["placement"] is None for event in started), "no fabricated (0,0) placement"
    assert projection.states[-1].players[0].supply_cap > state.players[0].supply_cap

    payload = projection_payload(projection, 60.0)
    assert payload["model_limits"], "static model limits must be published next to the curve"
    assert payload["planned_buildings"] == [], "an approximate placement must not be drawn"


def test_protoss_projection_builds_a_pylon() -> None:
    state = _state("protoss", buildings=(_building("nexus", "protoss/nexus"),))
    projection = _keep_supply("protoss", state, horizon=60.0)
    started = [event.payload["type_ref"] for event in projection.events if event.kind == "build_started"]
    assert started == ["protoss/pylon"], started


def test_zerg_projection_trains_an_overlord_and_raises_the_cap() -> None:
    state = _state(
        "zerg",
        buildings=(_building("hatch", "zerg/hatchery"),),
        units=(_larva("l1"), _larva("l2"), _larva("l3")),
        supply_used=14,
        supply_cap=14,
    )
    projection = _keep_supply("zerg", state, horizon=30.0)
    trained = [event for event in projection.events if event.kind == "unit_trained"]
    assert [event.payload["type_ref"] for event in trained] == ["zerg/overlord"], trained
    assert projection.states[-1].players[0].supply_cap == 22  # 14 + 8


def test_supply_warning_is_emitted_once_per_contiguous_block() -> None:
    def frame(game_time: float, used: int, cap: int) -> GameState:
        return replace(
            _state("terran"),
            game_time=game_time,
            players={0: replace(_state("terran").players[0], supply_used=used, supply_cap=cap)},
        )

    projection = Projection(
        states=[frame(0.0, 15, 15), frame(1.0, 15, 15), frame(2.0, 14, 15), frame(3.0, 15, 15)],
        events=[],
        start_time=0.0,
        horizon=5.0,
    )
    blocked = [warning for warning in projection.warnings() if warning.startswith("supply blocked")]
    assert len(blocked) == 2, blocked  # one per contiguous blocked block
