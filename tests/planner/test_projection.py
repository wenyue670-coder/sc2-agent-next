"""Planner projection tests (ADR-0003 / M5 subset)."""

from __future__ import annotations

import pytest

from game import (
    BuildingInstance,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
)
from game.completeness import IncompleteInitialStateError
from mechanics import TerranMechanics
from planner import ProductionModule, ProductionSpec, simulate


def _state(minerals: int = 500, vespene: int = 0, supply_used: int = 10, supply_cap: int = 15) -> GameState:
    return GameState(
        seq=0,
        game_time=100.0,
        tick=0,
        players={
            0: PlayerState(
                player_id=0,
                race="terran",
                minerals=minerals,
                vespene=vespene,
                supply_used=supply_used,
                supply_cap=supply_cap,
            )
        },
        units=(),
        buildings=(
            BuildingInstance(
                building_ref="cc",
                type_ref="terran/command_center",
                owner=0,
                placement=Placement.explicit(GridPos(40, 30), 5),
                hp=100,
                hp_max=100,
            ),
        ),
        map_layers={},
    )


def test_simulate_deterministic() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    spec = ProductionSpec(
        modules=[
            ProductionModule(instance_id="m0", module_ref="test", params={"keep_workers": 12}),
        ]
    )
    p1 = simulate(_state(), spec, mech, 5, cat)
    p2 = simulate(_state(), spec, mech, 5, cat)
    assert len(p1.states) == len(p2.states)
    assert [s.game_time for s in p1.states] == [s.game_time for s in p2.states]


def test_when_affordable_not_before_anchor() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    spec = ProductionSpec(modules=[])
    proj = simulate(_state(minerals=500), spec, mech, 5, cat)
    assert proj.when_affordable("terran/supply_depot", after=100.0, catalog=cat) >= 100.0


def test_incomplete_state_raises() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    # Simulate missing map_layers by creating a state without it is not possible
    # with the frozen dataclass; instead use a deliberately incomplete snapshot.
    from game import RawGameState

    raw = RawGameState(  # type: ignore[arg-type]
        seq=0,
        game_time=0.0,
        tick=0,
        players=None,  # type: ignore[arg-type]
        units=None,  # type: ignore[arg-type]
        buildings=None,  # type: ignore[arg-type]
        map_layers=None,  # type: ignore[arg-type]
    )
    with pytest.raises(IncompleteInitialStateError):
        simulate(raw, None, mech, 5, cat)  # type: ignore[arg-type]
