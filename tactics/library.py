"""In-memory library for user-generated tactical strategies."""

from __future__ import annotations

from dataclasses import dataclass, field

from flow.schemas import StrategySpec

from .generator import validate_strategy


@dataclass(slots=True)
class TacticsLibrary:
    strategies: dict[str, StrategySpec] = field(default_factory=dict)

    def register(self, spec: StrategySpec) -> dict[str, object]:
        errors = validate_strategy(spec)
        if errors:
            return {"ok": False, "errors": errors}
        self.strategies[spec.id] = spec
        return {"ok": True, "strategy_id": spec.id}

    def get(self, strategy_id: str) -> StrategySpec | None:
        return self.strategies.get(strategy_id)

    def all(self) -> list[dict[str, object]]:
        return [s.model_dump() for s in self.strategies.values()]
