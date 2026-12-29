"""Flow step interpreter (pure logic, no driver)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .atoms import EvaluationContext, apply_action, eval_predicate
from .ir import FlowIR


@dataclass(slots=True)
class FrameResult:
    actions: list[dict[str, Any]] = field(default_factory=list)
    exit_event: dict[str, Any] | None = None
    branch_id: str | None = None
    matched: bool = False


class FlowExecutor:
    """Evaluates one active step per game frame."""

    def evaluate(self, ir: FlowIR, step_id: str, ctx: EvaluationContext) -> FrameResult:
        step = next((s for s in ir.steps if s.step_id == step_id), None)
        if step is None:
            raise KeyError(f"step {step_id} not in FlowIR")
        for branch in step.branches:
            if branch.when is not None and not eval_predicate(branch.when, ctx):
                continue
            result = FrameResult(branch_id=branch.branch_id, matched=True)
            for action in branch.do:
                emitted = apply_action(action, ctx)
                if emitted is not None:
                    if emitted.get("type") in ("exit_step", "exit_strategy"):
                        result.exit_event = emitted
                        break
                    result.actions.append(emitted)
            return result
        return FrameResult(matched=False)
