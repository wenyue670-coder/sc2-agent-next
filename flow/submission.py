"""Flow submission gate (G4 / spec-005 §6).

Any Flow commit must pass:
1. schema validation;
2. Strategy/assembly compilation;
3. planner simulation when production_sequence is present.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from game import GameCatalog, GameState
from mechanics.base import RaceMechanics
from planner import ProductionModule, ProductionSpec, simulate

from .compiler import CompileError, FlowCompiler
from .module_library import load_builtin_strategies
from .schemas import FlowAssembly


@dataclass(slots=True)
class SubmissionResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    irs: list[Any] = field(default_factory=list)
    projection: Any | None = None


class FlowSubmissionGate:
    """Validate + compile + simulate a FlowAssembly before commit."""

    def __init__(
        self,
        catalog: GameCatalog,
        mechanics: RaceMechanics,
        horizon: float = 60.0,
        strategies: dict[str, Any] | None = None,
    ):
        self.catalog = catalog
        self.mechanics = mechanics
        self.horizon = horizon
        merged = dict(load_builtin_strategies())
        if strategies:
            merged.update(strategies)
        self.compiler = FlowCompiler(merged)

    def compile(self, assembly: FlowAssembly) -> list[Any]:
        """Compile and raise CompileError on failure (startup/reload use the same gate)."""
        result = self.submit(assembly)
        if not result.ok:
            raise CompileError(result.errors)
        return result.irs

    def submit(
        self, assembly: FlowAssembly | dict[str, Any], initial_state: GameState | None = None
    ) -> SubmissionResult:
        errors: list[str] = []

        if isinstance(assembly, dict):
            try:
                validated = FlowAssembly.model_validate(assembly)
            except ValidationError as exc:
                errors.append(f"schema: {exc}")
                return SubmissionResult(ok=False, errors=errors)
        else:
            validated = assembly

        # Compile strategies/groups.
        try:
            irs = self.compiler.compile_assembly(validated)
        except CompileError as exc:
            errors.extend(exc.errors)
            return SubmissionResult(ok=False, errors=errors)

        # Validate type_refs and (slot,type) granularity in compiled IRs.
        for ir in irs:
            for step in ir.steps:
                for branch in step.branches:
                    seen: dict[tuple[Any, Any], set[str | None]] = {}
                    for action in branch.do:
                        if action.get("op") != "group_action":
                            continue
                        kwargs = action.get("kwargs", {})
                        args = action.get("args", [])
                        slot = kwargs.get("slot") or (args[0] if args else None)
                        type_ref = kwargs.get("type") or (args[1] if len(args) > 1 else None)
                        act = kwargs.get("action") or (args[2] if len(args) > 2 else None)
                        # A dynamic type_ref is a predicate expression (worker_rush uses
                        # {"op": "param"}): it has no catalog id to resolve here and it is
                        # not hashable, so only static strings are validated in this pass.
                        static_type_ref = type_ref if isinstance(type_ref, str) else None
                        if static_type_ref is not None:
                            try:
                                self.catalog.resolve(static_type_ref)
                            except KeyError:
                                errors.append(f"step {step.step_id}: unknown type_ref {static_type_ref!r}")
                        key = (slot, static_type_ref if static_type_ref is not None else ("dynamic", repr(type_ref)))
                        seen.setdefault(key, set()).add(act)
                    for (slot, type_ref), acts in seen.items():
                        if len(acts) > 1:
                            errors.append(
                                f"step {step.step_id}: (slot={slot!r}, type={type_ref!r}) has multiple actions {sorted(a for a in acts if a is not None)}"
                            )

        # Static share feasibility (spec-005 §6): overcommit is rejected offline.
        share_sums: dict[str, int] = {}
        for group in validated.groups:
            pool_key = group.allocation.pool_key
            share_sums[pool_key] = share_sums.get(pool_key, 0) + (group.allocation.share or 0)
        for pool_key, total in share_sums.items():
            if total > 100:
                errors.append(f"pool_key {pool_key!r} share sum {total} > 100")

        # Simulate production changes if there is a production sequence.
        projection = None
        if validated.production_sequence:
            if initial_state is None:
                errors.append("simulate requires initial_state when production_sequence is present")
                return SubmissionResult(ok=False, errors=errors, irs=irs)
            spec = ProductionSpec(
                modules=[
                    ProductionModule(
                        instance_id=m.instance_id,
                        module_ref=m.module_ref,
                        version=m.version,
                        params=m.params,
                    )
                    for m in validated.production_sequence
                ]
            )
            try:
                projection = simulate(initial_state, spec, self.mechanics, self.horizon, self.catalog)
            except Exception as exc:  # pragma: no cover - defensive
                errors.append(f"simulate: {exc}")

        return SubmissionResult(ok=not errors, errors=errors, irs=irs, projection=projection)
