"""Flow compiler tests (spec-002/004)."""

from __future__ import annotations

import pytest

from flow.compiler import CompileError, FlowCompiler, compile_strategy
from flow.ir import compute_ir_hash
from flow.module_library import load_builtin_strategies
from flow.schemas import (
    BranchSpec,
    FlowAssembly,
    SlotSpec,
    StepSpec,
    StrategyInstanceSpec,
    StrategySpec,
)


def test_bio_push_compiles_and_hash_deterministic() -> None:
    strategies = load_builtin_strategies()
    compiler = FlowCompiler(strategies)
    assembly = FlowAssembly(
        id="a",
        race="terran",
        groups=[],
        strategy_instances=[
            StrategyInstanceSpec(
                instance_id="s1",
                strategy_ref="bio_push",
                bindings={"main": "G1"},
                params={"min_marines": 12, "min_medivacs": 2, "target_region": "enemy_natural"},
            )
        ],
    )
    irs = compiler.compile_assembly(assembly)
    assert len(irs) == 1
    ir = irs[0]
    assert ir.initial_step == "formup"
    assert compute_ir_hash(ir) == ir.ir_hash
    # Same input compiles to same hash.
    irs2 = compiler.compile_assembly(assembly)
    assert irs2[0].ir_hash == ir.ir_hash


def test_unknown_slot_rejected() -> None:
    strategy = StrategySpec(
        id="bad",
        version=1,
        group_slots=[SlotSpec(name="main")],
        initial_step="s1",
        steps=[
            StepSpec(
                step_id="s1",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when={"op": "group_count", "args": ["missing"]},
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            )
        ],
        edges=[],
    )
    with pytest.raises(CompileError) as exc:
        compile_strategy(strategy)
    assert any("unknown slot" in e for e in exc.value.errors)


def test_unknown_action_rejected() -> None:
    strategy = StrategySpec(
        id="bad",
        version=1,
        group_slots=[SlotSpec(name="main")],
        initial_step="s1",
        steps=[
            StepSpec(
                step_id="s1",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[{"op": "fly_away"}],
                    )
                ],
            )
        ],
        edges=[],
    )
    with pytest.raises(CompileError) as exc:
        compile_strategy(strategy)
    assert any("unknown action" in e for e in exc.value.errors)


def test_exit_step_without_edge_rejected() -> None:
    strategy = StrategySpec(
        id="bad",
        version=1,
        group_slots=[SlotSpec(name="main")],
        initial_step="s1",
        steps=[
            StepSpec(
                step_id="s1",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[{"op": "exit_step", "args": ["done", "NOPE"]}],
                    )
                ],
            )
        ],
        edges=[],
    )
    with pytest.raises(CompileError) as exc:
        compile_strategy(strategy)
    assert any("no matching edge" in e for e in exc.value.errors)
