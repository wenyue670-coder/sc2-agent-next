"""Compiler static-gate tests (004 remediation, phase 3).

Three holes the compiler used to have, each of which let a strategy look correct while a
part of it could never run:

1. only branch conditions were validated, so an unknown atom inside a group_action target
   only failed at runtime - inside the live loop's catch-all, i.e. invisibly;
2. an exit_step needed a matching edge, but an edge needed no producer, so bio_push and
   hold_ramp shipped failed/UNITS_LOST edges no branch could ever emit (their retreat step
   was dead code);
3. a step unreachable from initial_step was accepted.
"""

from __future__ import annotations

import pytest

from flow.compiler import CompileError, compile_strategy, predicate_ops_used
from flow.module_library import load_builtin_strategies
from flow.schemas import (
    BranchSpec,
    EdgeSpec,
    ParamSpec,
    SlotSpec,
    StepSpec,
    StrategySpec,
)


def _strategy(**overrides) -> StrategySpec:
    base = dict(
        id="probe",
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
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            )
        ],
        edges=[],
    )
    base.update(overrides)
    return StrategySpec(**base)


def test_builtin_strategies_still_compile() -> None:
    for name, strategy in load_builtin_strategies().items():
        compile_strategy(strategy)  # must not raise
        assert predicate_ops_used(strategy), name


def test_unknown_atom_inside_an_action_target_is_rejected() -> None:
    strategy = _strategy(
        steps=[
            StepSpec(
                step_id="s1",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[
                            {
                                "op": "group_action",
                                "kwargs": {
                                    "slot": "main",
                                    "type": "terran/marine",
                                    "action": "move_to",
                                    "params": {"target": {"op": "teleport_center"}},
                                },
                            },
                            {"op": "exit_strategy", "args": ["done", "SAFE"]},
                        ],
                    )
                ],
            )
        ]
    )
    with pytest.raises(CompileError) as exc:
        compile_strategy(strategy)
    assert "teleport_center" in str(exc.value)


def test_edge_without_a_producing_branch_is_rejected() -> None:
    strategy = _strategy(
        steps=[
            StepSpec(
                step_id="s1",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            ),
            StepSpec(
                step_id="s2",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            ),
        ],
        edges=[EdgeSpec(from_="s1", to="s2", kind="failed", reason="UNITS_LOST")],
    )
    with pytest.raises(CompileError) as exc:
        compile_strategy(strategy)
    assert "unreachable" in str(exc.value) and "UNITS_LOST" in str(exc.value)


def test_step_unreachable_from_initial_step_is_rejected() -> None:
    strategy = _strategy(
        steps=[
            StepSpec(
                step_id="s1",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            ),
            StepSpec(
                step_id="orphan",
                branches=[
                    BranchSpec(
                        branch_id="b1",
                        when=None,
                        do=[{"op": "exit_strategy", "args": ["done", "SAFE"]}],
                    )
                ],
            ),
        ]
    )
    with pytest.raises(CompileError) as exc:
        compile_strategy(strategy)
    assert "unreachable from initial_step" in str(exc.value)


def test_declared_param_defaults_reach_the_ir() -> None:
    strategy = _strategy(
        params={
            "hold_region": ParamSpec(type="region", default="ramp"),
            "min_units": ParamSpec(type="int", default=8),
        }
    )
    ir = compile_strategy(strategy)
    assert ir.params["hold_region"] == "ramp"
    assert ir.params["min_units"] == 8
    # An explicit value still wins.
    ir2 = compile_strategy(strategy, params={"hold_region": "natural"})
    assert ir2.params["hold_region"] == "natural"
    assert ir2.params["min_units"] == 8


def test_retreat_paths_of_the_builtins_are_now_reachable() -> None:
    """The dead-edge check exists because these two shipped with unreachable retreats."""
    for name in ("bio_push", "hold_ramp"):
        strategy = load_builtin_strategies()[name]
        produced = {
            (step.step_id, action["args"][0], action["args"][1])
            for step in strategy.steps
            for branch in step.branches
            for action in branch.do
            if action.get("op") == "exit_step"
        }
        for edge in strategy.edges:
            assert (edge.from_, edge.kind, edge.reason) in produced, f"{name}: {edge.from_} {edge.reason}"
        assert any(edge.to == "retreat" for edge in strategy.edges), name
