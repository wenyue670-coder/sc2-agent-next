"""tactics: programmable tactical script authoring (natural language -> Flow StrategySpec)."""

from .generator import edit_strategy, generate_strategy, validate_strategy
from .library import TacticsLibrary

__all__ = ["TacticsLibrary", "edit_strategy", "generate_strategy", "validate_strategy"]
