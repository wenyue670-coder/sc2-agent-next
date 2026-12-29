"""Flow submission gate tests (G4)."""

from __future__ import annotations

from flow.schemas import FlowAssembly, ProductionInstanceSpec, StrategyInstanceSpec
from flow.submission import FlowSubmissionGate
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
        players={0: PlayerState(player_id=0, race="terran", minerals=500, vespene=100, supply_used=10, supply_cap=15)},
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


def _assembly() -> FlowAssembly:
    return FlowAssembly(
        id="test",
        race="terran",
        groups=[],
        strategy_instances=[
            StrategyInstanceSpec(
                instance_id="s1",
                strategy_ref="bio_push",
                bindings={"main": "G1"},
                params={"min_marines": 1, "min_medivacs": 0, "target_region": "enemy_natural"},
            )
        ],
    )


def test_valid_assembly_passes() -> None:
    gate = FlowSubmissionGate(GameCatalog.load_all(), TerranMechanics())
    result = gate.submit(_assembly(), _state())
    assert result.ok, result.errors
    assert result.irs


def test_production_requires_initial_state() -> None:
    gate = FlowSubmissionGate(GameCatalog.load_all(), TerranMechanics())
    assembly = _assembly()
    assembly.production_sequence = [ProductionInstanceSpec(instance_id="m0", module_ref="any", params={})]
    result = gate.submit(assembly, None)
    assert not result.ok
    assert any("initial_state" in e for e in result.errors)


def test_invalid_strategy_ref_fails() -> None:
    gate = FlowSubmissionGate(GameCatalog.load_all(), TerranMechanics())
    assembly = _assembly()
    assembly.strategy_instances[0].strategy_ref = "does_not_exist"
    result = gate.submit(assembly, _state())
    assert not result.ok
    assert any("not found" in e for e in result.errors)
