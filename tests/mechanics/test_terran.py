"""Terran mechanics tests (M2)."""

from __future__ import annotations

from game import (
    BuildingInstance,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
)
from mechanics import TerranMechanics


def _state(minerals: int = 500, vespene: int = 100, supply_used: int = 12, supply_cap: int = 15) -> GameState:
    return GameState(
        seq=0,
        game_time=0.0,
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
            BuildingInstance(
                building_ref="rax",
                type_ref="terran/barracks",
                owner=0,
                placement=Placement.explicit(GridPos(45, 30), 3),
                hp=100,
                hp_max=100,
            ),
        ),
        map_layers={},
    )


def test_can_build_supply_depot() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    ok, problems = mech.can_build(_state(), cat, "terran/supply_depot", Placement.explicit(GridPos(50, 30), 2))
    assert ok, problems


def test_build_requires_placement() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    ok, problems = mech.can_build(_state(), cat, "terran/supply_depot", None)
    assert not ok
    assert "MISSING_PLACEMENT" in problems


def test_can_train_marine_with_barracks() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    state = _state()
    producer = next(b for b in state.buildings if b.type_ref == "terran/barracks")
    ok, problems = mech.can_train(state, cat, "terran/marine", producer)
    assert ok, problems


def test_cannot_train_when_supply_blocked() -> None:
    cat = GameCatalog.load_all()
    mech = TerranMechanics()
    ok, problems = mech.can_train(_state(supply_used=15, supply_cap=15), cat, "terran/marine")
    assert not ok
    assert any("supply" in p for p in problems)
