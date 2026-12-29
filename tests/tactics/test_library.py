"""TacticsLibrary tests."""

from __future__ import annotations

from flow.schemas import StrategySpec
from tactics import TacticsLibrary, generate_strategy


def test_register_and_list() -> None:
    lib = TacticsLibrary()
    spec = generate_strategy("追猎拉扯", race="protoss")
    result = lib.register(spec)
    assert result["ok"] is True
    assert lib.get(spec.id) is not None
    assert lib.all()[0]["id"] == spec.id


def test_register_rejects_invalid() -> None:
    lib = TacticsLibrary()
    spec = StrategySpec(id="bad", initial_step="missing", steps=[])
    result = lib.register(spec)
    assert result["ok"] is False
    assert result["errors"]
