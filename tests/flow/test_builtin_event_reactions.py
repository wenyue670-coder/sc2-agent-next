"""Built-in strategies must consume the event data the runtime now provides (005 step 7).

ADR-0033/0035 gave the runtime real combat events, but for a while nothing consumed them: the
built-in strategies still decided everything from hp ratios and enemy counts, so attribution and
casualty events were computed and thrown away.

These tests also guard the failure mode that made the old UNITS_LOST edges dead: a branch that
reads an undeclared param evaluates to None, the comparison fails inside the executor's guard,
and the branch is silently never taken.
"""

from __future__ import annotations

from flow.atoms import ATOM_DATA_DEPS
from flow.compiler import FlowCompiler
from flow.module_library import BIO_PUSH, HOLD_RAMP, load_builtin_strategies
from flow.schemas import FlowAssembly, StrategyInstanceSpec

STRATEGIES = (BIO_PUSH, HOLD_RAMP)


def _params_read(node: object, found: set[str]) -> None:
    if isinstance(node, dict):
        if node.get("op") == "param":
            args = node.get("args") or []
            if args and isinstance(args[0], str):
                found.add(args[0])
        for value in node.values():
            _params_read(value, found)
    elif isinstance(node, list | tuple):
        for value in node:
            _params_read(value, found)


def _ops_used(node: object, found: set[str]) -> None:
    if isinstance(node, dict):
        op = node.get("op")
        if isinstance(op, str):
            found.add(op)
        for value in node.values():
            _ops_used(value, found)
    elif isinstance(node, list | tuple):
        for value in node:
            _ops_used(value, found)


def test_every_param_a_branch_reads_is_declared() -> None:
    for spec in STRATEGIES:
        read: set[str] = set()
        for step in spec.steps:
            for branch in step.branches:
                _params_read(branch.when, read)
                _params_read(branch.do, read)
        missing = read - set(spec.params)
        assert not missing, f"{spec.id} reads undeclared params {missing}: those branches are dead"


def test_both_strategies_react_to_real_combat_events() -> None:
    for spec in STRATEGIES:
        ops: set[str] = set()
        for step in spec.steps:
            for branch in step.branches:
                _ops_used(branch.when, ops)
                _ops_used(branch.do, ops)
        assert "under_attack" in ops, f"{spec.id} ignores being shot at"
        assert "event_occurred" in ops, f"{spec.id} ignores casualty events"
        assert "clear_event" in ops, f"{spec.id} latches an event forever"


def test_the_event_atoms_they_use_are_declared_as_supplied() -> None:
    """The atoms must be in the data-dependency contract, or live would silently answer False."""
    for op in ("under_attack", "event_occurred"):
        assert op in ATOM_DATA_DEPS


def test_the_updated_strategies_still_compile() -> None:
    """The compiler enforces reachability, live edges and action params: new branches must pass."""
    compiler = FlowCompiler(load_builtin_strategies())
    for spec in STRATEGIES:
        assembly = FlowAssembly(
            id=f"a_{spec.id}",
            race="terran",
            groups=[],
            strategy_instances=[
                StrategyInstanceSpec(instance_id="s1", strategy_ref=spec.id, bindings={"main": "G1"}, params={})
            ],
        )
        irs = compiler.compile_assembly(assembly)
        assert len(irs) == 1
        ir = irs[0]
        # The declared default must actually reach the IR, or the new branches read None.
        assert ir.params.get("retreat_casualty_hp_ratio") == 0.6
