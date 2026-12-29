"""Flow compiler: validate and compile Strategy/FlowAssembly to FlowIR.

Compilation is deterministic; the same input always yields the same FlowIR.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator
from typing import Any

from .atoms import ACTION_OPS, KNOWN_ACTIONS, PREDICATE_OPS
from .ir import BranchIR, FlowIR, StepIR, compute_ir_hash
from .schemas import FlowAssembly, StrategySpec
from .signatures import check_predicates


class CompileError(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _walk_ast(node: Any) -> Iterator[Any]:
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk_ast(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_ast(v)


def iter_predicate_nodes(strategy: StrategySpec) -> Iterator[Any]:
    """Every predicate AST node in a strategy: branch conditions AND action operands.

    Action operands (``group_action`` params / dynamic ``type``, ``set_local`` values,
    timer durations, ...) are predicate expressions too, so they belong to the same
    validation and dependency analysis.  Leaving them out is how a target expression could
    reference an atom nobody validated.
    """
    for step in strategy.steps:
        for branch in step.branches:
            if branch.when is not None:
                yield from _walk_ast(branch.when)
            for action in branch.do:
                for key, value in action.items():
                    if key == "op":
                        continue  # the action op itself is checked against ACTION_OPS
                    yield from _walk_ast(value)


def predicate_ops_used(strategy: StrategySpec) -> set[str]:
    """All predicate ops a strategy evaluates, conditions and operands alike."""
    return {str(node["op"]) for node in iter_predicate_nodes(strategy) if isinstance(node.get("op"), str)}


def _validate_strategy(strategy: StrategySpec) -> list[str]:
    # Shape first: the checks below index into ``args``, so a malformed container/arity must
    # become a CompileError here instead of escaping as IndexError/TypeError.
    shape_errors = check_predicates(iter_predicate_nodes(strategy))
    if shape_errors:
        return [f"strategy {strategy.id}: {message}" for message in shape_errors]
    errors: list[str] = []
    slot_names = {s.name for s in strategy.group_slots}
    step_ids = {s.step_id for s in strategy.steps}
    if strategy.initial_step not in step_ids:
        errors.append(f"initial_step {strategy.initial_step!r} not in steps")
    for step in strategy.steps:
        for branch in step.branches:
            if branch.when is not None:
                for node in _walk_ast(branch.when):
                    op = node.get("op")
                    if op is None:
                        continue
                    if op in ("and", "or", "not", "==", "!=", "<", "<=", ">", ">="):
                        continue
                    if op not in PREDICATE_OPS:
                        errors.append(f"step {step.step_id} branch {branch.branch_id}: unknown predicate op {op}")
                    if op == "group_count":
                        args = node.get("args", [])
                        if args and args[0] not in slot_names:
                            errors.append(f"step {step.step_id}: unknown slot {args[0]!r}")
                    if op in (
                        "arrived",
                        "distance_between",
                        "group_center_in_region",
                        "group_hp_ratio",
                        "engaged",
                        "under_attack",
                    ):
                        args = node.get("args", [])
                        if args and args[0] not in slot_names:
                            errors.append(f"step {step.step_id}: unknown slot {args[0]!r}")
            for action in branch.do:
                aop = action.get("op")
                if aop not in ACTION_OPS:
                    errors.append(f"step {step.step_id} branch {branch.branch_id}: unknown action op {aop}")
                    continue
                if aop == "group_action":
                    kwargs = action.get("kwargs", {})
                    args = action.get("args", [])
                    slot = kwargs.get("slot") or (args[0] if args else None)
                    type_ref = kwargs.get("type") or (args[1] if len(args) > 1 else None)
                    act = kwargs.get("action") or (args[2] if len(args) > 2 else None)
                    if slot not in slot_names:
                        errors.append(f"step {step.step_id}: group_action references unknown slot {slot!r}")
                    if act not in KNOWN_ACTIONS:
                        errors.append(f"step {step.step_id}: unknown action {act!r}")
                    if not type_ref:
                        errors.append(f"step {step.step_id}: group_action missing type_ref")
                if aop in ("exit_step", "exit_strategy"):
                    args = action.get("args", [])
                    if len(args) < 2:
                        errors.append(f"step {step.step_id}: {aop} needs kind and reason")
    # Action operands are predicate expressions too (e.g. a group_action target); an
    # unknown op there used to slip through and only fail at runtime, inside the live
    # loop's catch-all.
    for node in iter_predicate_nodes(strategy):
        op = node.get("op")
        if isinstance(op, str) and op not in PREDICATE_OPS:
            errors.append(f"strategy {strategy.id}: unknown predicate op {op} in an action operand")
    # Edges.
    edge_by_from_reason: dict[tuple[str, str, str], Any] = {}
    for edge in strategy.edges:
        if edge.from_ not in step_ids:
            errors.append(f"edge from unknown step {edge.from_!r}")
        if edge.to not in step_ids:
            errors.append(f"edge to unknown step {edge.to!r}")
        key = (edge.from_, edge.kind, edge.reason)
        if key in edge_by_from_reason:
            errors.append(f"duplicate edge {edge.from_} {edge.kind}/{edge.reason}")
        edge_by_from_reason[key] = edge
    # Every exit_step must have a matching edge.
    exit_step_keys: set[tuple[str, str, str]] = set()
    for step in strategy.steps:
        for branch in step.branches:
            for action in branch.do:
                if action.get("op") == "exit_step":
                    args = action.get("args", [])
                    key = (step.step_id, args[0], args[1])
                    exit_step_keys.add(key)
                    if key not in edge_by_from_reason:
                        errors.append(f"step {step.step_id}: exit_step({args[0]}, {args[1]}) has no matching edge")
    # ... and the reverse: an edge nobody can trigger is a dead branch that reads like a
    # designed behaviour (bio_push / hold_ramp declared failed/UNITS_LOST edges to a
    # retreat step that no branch could ever reach).
    for key in edge_by_from_reason:
        if key not in exit_step_keys:
            errors.append(
                f"edge {key[0]} {key[1]}/{key[2]} is unreachable: no branch in step {key[0]} emits "
                f"exit_step({key[1]}, {key[2]})"
            )
    # Bounded loop / reachability check: each step must be able to reach an exit_strategy.
    graph: dict[str, list[str]] = {s: [] for s in step_ids}
    for edge in strategy.edges:
        graph[edge.from_].append(edge.to)
    # Every step must also be reachable FROM the initial step, otherwise it is dead weight
    # that pretends to be part of the strategy.
    reachable: set[str] = set()
    queue = deque([strategy.initial_step])
    while queue:
        sid = queue.popleft()
        if sid in reachable or sid not in step_ids:
            continue
        reachable.add(sid)
        queue.extend(graph.get(sid, []))
    for step in strategy.steps:
        if step.step_id not in reachable:
            errors.append(f"step {step.step_id} is unreachable from initial_step {strategy.initial_step!r}")
    for step in strategy.steps:
        if any(a.get("op") == "exit_strategy" for br in step.branches for a in br.do):
            continue
        # BFS through graph for a step containing exit_strategy.
        seen: set[str] = set()
        q = deque([step.step_id])
        found = False
        while q:
            sid = q.popleft()
            if sid in seen:
                continue
            seen.add(sid)
            target = next((s for s in strategy.steps if s.step_id == sid), None)
            if target and any(a.get("op") == "exit_strategy" for br in target.branches for a in br.do):
                found = True
                break
            q.extend(graph.get(sid, []))
        if not found:
            errors.append(f"step {step.step_id} cannot reach exit_strategy (unbounded or dead)")
    return errors


def compile_strategy(
    strategy: StrategySpec,
    bindings: dict[str, str | None] | None = None,
    params: dict[str, Any] | None = None,
    seq: int = 0,
) -> FlowIR:
    errors = _validate_strategy(strategy)
    if errors:
        raise CompileError(errors)
    bindings = bindings or {}
    params = params or {}
    # Declared defaults are part of the strategy contract: a param the caller does not
    # supply must fall back to ParamSpec.default, otherwise `param(name)` evaluates to
    # None at runtime and every predicate that reads it silently degrades to false
    # (e.g. hold_ramp's hold_region / min_units when attached without explicit params).
    effective_params: dict[str, Any] = {
        name: spec.default for name, spec in strategy.params.items() if spec.default is not None
    }
    effective_params.update(params)
    for slot in strategy.group_slots:
        if slot.name not in bindings:
            bindings[slot.name] = None
    for key in bindings:
        if key not in {s.name for s in strategy.group_slots}:
            raise CompileError([f"binding slot {key!r} not in group_slots"])
    ir = FlowIR(
        compiled_at_seq=seq,
        source={
            "strategy_id": strategy.id,
            "strategy_version": strategy.version,
            "manifest_hash": "pending",
            # Which params may change without resetting a running instance (ADR-0013).
            # ParamSpec.live_editable existed for a long time and nothing read it, so a
            # structural edit and a knob tweak were treated identically at reload.
            "hot_params": sorted(name for name, spec in strategy.params.items() if spec.live_editable),
        },
        bindings=dict(bindings),
        params=effective_params,
        group_slots=[{"name": s.name, "bound_group_id": bindings.get(s.name)} for s in strategy.group_slots],
        initial_step=strategy.initial_step,
        steps=[
            StepIR(
                step_id=s.step_id,
                locals=dict(s.locals),
                progress=s.progress,
                branches=[BranchIR(branch_id=b.branch_id, when=b.when, do=list(b.do)) for b in s.branches],
            )
            for s in strategy.steps
        ],
        edges=[
            {
                "from": e.from_,
                "to": e.to,
                "kind": e.kind,
                "reason": e.reason,
                "max_iterations": e.max_iterations,
            }
            for e in strategy.edges
        ],
        on_exit=strategy.on_exit,
        loop_limits={"max_step_transitions": strategy.loop_limits.max_step_transitions},
    )
    ir.ir_hash = compute_ir_hash(ir)
    return ir


class FlowCompiler:
    def __init__(self, strategies: dict[str, StrategySpec] | None = None):
        self.strategies: dict[str, StrategySpec] = strategies or {}

    def register(self, strategy: StrategySpec) -> None:
        self.strategies[strategy.id] = strategy

    def compile_assembly(self, assembly: FlowAssembly) -> list[FlowIR]:
        results: list[FlowIR] = []
        errors: list[str] = []
        for inst in assembly.strategy_instances:
            strategy = self.strategies.get(inst.strategy_ref)
            if strategy is None:
                errors.append(f"strategy {inst.strategy_ref!r} not found")
                continue
            try:
                results.append(
                    compile_strategy(strategy, bindings=dict(inst.bindings), params=dict(inst.params), seq=0)
                )
            except CompileError as exc:
                errors.extend(exc.errors)
        if errors:
            raise CompileError(errors)
        return results
