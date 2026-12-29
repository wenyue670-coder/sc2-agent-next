"""Constraint validator tests (M4)."""

from __future__ import annotations

from constraint import ConstraintValidator
from game import (
    BuildingInstance,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
)
from mechanics import TerranMechanics


def _state() -> GameState:
    return GameState(
        seq=0,
        game_time=0.0,
        tick=0,
        players={0: PlayerState(player_id=0, race="terran", minerals=500, vespene=0, supply_used=10, supply_cap=15)},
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


def test_valid_build_has_no_errors() -> None:
    cat = GameCatalog.load_all()
    v = ConstraintValidator(cat, TerranMechanics())
    errors = v.can_build(_state(), "terran/supply_depot", Placement.explicit(GridPos(50, 30), 2))
    assert errors == []


def test_overlap_returns_structured_error() -> None:
    cat = GameCatalog.load_all()
    v = ConstraintValidator(cat, TerranMechanics())
    existing = [Placement.explicit(GridPos(50, 30), 2)]
    errors = v.can_build(_state(), "terran/supply_depot", Placement.explicit(GridPos(51, 30), 2), existing)
    assert any(e.code == "PLACEMENT_OVERLAP" for e in errors)


def test_missing_placement_returns_error() -> None:
    cat = GameCatalog.load_all()
    v = ConstraintValidator(cat, TerranMechanics())
    errors = v.can_build(_state(), "terran/supply_depot", None)
    assert any("MISSING_PLACEMENT" in e.message for e in errors)
