"""Strategy administration surface (A3), extracted from core.live_pipeline.

register/apply/patch/list plus the custom-strategy dictionary.  The pipeline keeps
thin @_synchronized delegates; _setup_editor reads all_strategies() from here."""

from __future__ import annotations

import logging
from typing import Any

from core.service_context import StrategyContext
from flow.editor import EditResult
from flow.module_library import load_builtin_strategies
from flow.schemas import FlowAssembly, StrategySpec


class StrategyAdmin:
    """Extracted from LivePipeline (A3); holds a live reference to the pipeline."""

    def __init__(self, pipeline: StrategyContext) -> None:
        self._p: StrategyContext = pipeline
        self.custom_strategies: dict[str, StrategySpec] = {}

    def all_strategies(self) -> dict[str, StrategySpec]:
        merged = dict(load_builtin_strategies())
        merged.update(self.custom_strategies)
        return merged

    def register_strategy(self, spec: StrategySpec) -> dict[str, Any]:
        """Register a user-generated StrategySpec so it can be attached live."""
        from tactics.generator import validate_strategy

        errors = validate_strategy(spec)
        if errors:
            return {"ok": False, "errors": errors}
        self.custom_strategies[spec.id] = spec
        if self._p.editor is not None:
            self._p.editor.gate.compiler.strategies = self.all_strategies()
        return {"ok": True, "strategy_id": spec.id}

    def apply_strategy(
        self,
        spec: StrategySpec,
        instance_id: str | None = None,
        group_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Register and attach a generated strategy to a live group."""
        registered = self.register_strategy(spec)
        if not registered["ok"]:
            return registered
        instance_id = instance_id or f"{spec.id}_instance"
        group_id = group_id or self._p.config.group_id
        patch = {
            "op": "attach_strategy",
            "instance_id": instance_id,
            "strategy_ref": spec.id,
            "bindings": {"main": group_id},
            "params": params or {},
        }
        if self._p.editor is None:
            return {"ok": False, "error": "策略编辑器还没就绪"}
        result = self.apply_patch(patch)
        return {
            "ok": result.ok,
            "errors": result.errors,
            "instance_id": instance_id,
            "strategy_ref": spec.id,
        }

    def apply_patch(self, patch: dict[str, Any]) -> EditResult:
        """Apply a flow patch and reload atomically under the pipeline lock.

        The API used to receive the FlowEditor itself, so ``/api/flow/patch`` mutated the
        assembly on the HTTP thread while the game thread was compiling it.  Entry points
        into live state belong to the pipeline, which owns the lock.

        Since B4 the reload happens synchronously: a patch that cannot be applied to the
        running game is rolled back (assembly restored) and reported as ``ok=False`` instead
        of returning success and leaving editor/executor out of sync.
        """
        if self._p.editor is None:
            raise RuntimeError("flow editor not ready")
        before = self._p.editor.assembly.model_dump_json()
        result = self._p.editor.apply_patch(patch)
        if not result.ok:
            return result
        try:
            self._p._reload_flow()
        except Exception as exc:  # noqa: BLE001 - rollback is the contract
            self._p.editor.assembly = FlowAssembly.model_validate_json(before)
            self._p._last_assembly_json = before
            self._p._next_reload_attempt = 0.0
            self._p._flow_reload_error = f"{type(exc).__name__}: {exc}"
            logger.warning("flow patch rejected, assembly rolled back: %s", exc)
            return EditResult(ok=False, errors=[f"reload failed: {type(exc).__name__}: {exc}"])
        self._p._last_assembly_json = self._p.editor.assembly.model_dump_json()
        self._p._next_reload_attempt = 0.0
        self._p._flow_reload_error = None
        return result

    def list_custom_strategies(self) -> list[dict[str, Any]]:
        return [s.model_dump() for s in self.custom_strategies.values()]


logger = logging.getLogger(__name__)
