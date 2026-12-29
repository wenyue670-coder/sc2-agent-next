"""FlowEditor: apply live assembly patches with submission gate and rollback."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from game import GameCatalog, GameState
from mechanics.base import RaceMechanics

from .schemas import FlowAssembly, GroupSpec, ProductionInstanceSpec, StrategyInstanceSpec
from .submission import FlowSubmissionGate


@dataclass(slots=True)
class EditResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    assembly: FlowAssembly | None = None


class FlowEditor:
    """Holds the current FlowAssembly and applies validated patches."""

    def __init__(
        self,
        assembly: FlowAssembly,
        catalog: GameCatalog,
        mechanics: RaceMechanics,
        initial_state: GameState | None = None,
        strategies: dict[str, Any] | None = None,
    ):
        self.assembly = assembly
        self.gate = FlowSubmissionGate(catalog, mechanics, strategies=strategies)
        self.initial_state = initial_state

    def apply_patch(self, patch: dict[str, Any]) -> EditResult:
        op = patch.get("op")
        if op not in {
            "set_param",
            "attach_strategy",
            "detach_strategy",
            "create_group",
            "release_group",
            "insert_production",
            "remove_production",
            "set_production_order",
        }:
            return EditResult(ok=False, errors=[f"operation {op!r} is not an assembly edit (runtime-only or unknown)"])

        snapshot = self.assembly.model_copy(deep=True)
        try:
            self._apply(op, patch)
        except Exception as exc:  # pragma: no cover - defensive
            self.assembly = snapshot
            return EditResult(ok=False, errors=[f"apply {op}: {exc}"])

        try:
            result = self.gate.submit(self.assembly, self.initial_state)
        except Exception as exc:  # noqa: BLE001 - the gate must never leave a half-applied patch
            self.assembly = snapshot
            return EditResult(ok=False, errors=[f"gate {op}: {type(exc).__name__}: {exc}"])
        if not result.ok:
            self.assembly = snapshot
            return EditResult(ok=False, errors=result.errors)
        return EditResult(ok=True, assembly=self.assembly)

    def _apply(self, op: str, patch: dict[str, Any]) -> None:
        if op == "set_param":
            instance_id = patch["instance_id"]
            path = patch["path"]
            value = patch["value"]
            for inst in self.assembly.strategy_instances:
                if inst.instance_id == instance_id:
                    inst.params[path] = value
                    return
            for inst in self.assembly.production_sequence:
                if inst.instance_id == instance_id:
                    inst.params[path] = value
                    return
            raise KeyError(f"instance {instance_id} not found")
        if op == "attach_strategy":
            inst = StrategyInstanceSpec(
                instance_id=patch["instance_id"],
                strategy_ref=patch["strategy_ref"],
                version=patch.get("version", 1),
                bindings=patch.get("bindings", {}),
                params=patch.get("params", {}),
            )
            for i, old in enumerate(self.assembly.strategy_instances):
                if old.instance_id == inst.instance_id:
                    self.assembly.strategy_instances[i] = inst
                    return
            self.assembly.strategy_instances.append(inst)
        if op == "detach_strategy":
            self.assembly.strategy_instances = [
                s for s in self.assembly.strategy_instances if s.instance_id != patch["instance_id"]
            ]
        if op == "create_group":
            self.assembly.groups.append(GroupSpec.model_validate(patch["spec"]))
        if op == "release_group":
            self.assembly.groups = [g for g in self.assembly.groups if g.group_id != patch["group_id"]]
        if op == "insert_production":
            inst = ProductionInstanceSpec(
                instance_id=patch["instance_id"],
                module_ref=patch["module_ref"],
                version=patch.get("version", 1),
                params=patch.get("params", {}),
            )
            position = patch.get("position")
            if position is None:
                self.assembly.production_sequence.append(inst)
            else:
                self.assembly.production_sequence.insert(position, inst)
        if op == "remove_production":
            self.assembly.production_sequence = [
                p for p in self.assembly.production_sequence if p.instance_id != patch["instance_id"]
            ]
        if op == "set_production_order":
            order = patch["order"]
            by_id = {p.instance_id: p for p in self.assembly.production_sequence}
            self.assembly.production_sequence = [by_id[i] for i in order]
