"""FlowEditor tests (G3/G4)."""

from __future__ import annotations

from flow.editor import FlowEditor
from flow.schemas import FlowAssembly, StrategyInstanceSpec
from game import GameCatalog
from mechanics import TerranMechanics


def _assembly() -> FlowAssembly:
    return FlowAssembly(
        id="live",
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


def test_set_param_success() -> None:
    editor = FlowEditor(_assembly(), GameCatalog.load_all(), TerranMechanics())
    result = editor.apply_patch({"op": "set_param", "instance_id": "s1", "path": "min_marines", "value": 8})
    assert result.ok, result.errors
    assert editor.assembly.strategy_instances[0].params["min_marines"] == 8


def test_runtime_only_op_rejected() -> None:
    editor = FlowEditor(_assembly(), GameCatalog.load_all(), TerranMechanics())
    before = editor.assembly.model_copy(deep=True)
    result = editor.apply_patch({"op": "pause_strategy", "instance_id": "s1"})
    assert not result.ok
    assert editor.assembly == before


def test_invalid_attach_rolls_back() -> None:
    editor = FlowEditor(_assembly(), GameCatalog.load_all(), TerranMechanics())
    before = editor.assembly.model_copy(deep=True)
    result = editor.apply_patch(
        {
            "op": "attach_strategy",
            "instance_id": "s2",
            "strategy_ref": "not_exist",
            "bindings": {"main": "G2"},
            "params": {},
        }
    )
    assert not result.ok
    assert editor.assembly == before
