"""Shared base facts: which types we already own completed, and what is still missing.

This module sits below ``mechanics``: it only depends on the ``game`` state types and the
standard library, so every layer can consume the same definition without game importing
upward (ADR-0001).  It answers only "does this type exist, completed and owned by us";
counts, capacity and production are different questions and stay out of it.
"""

from __future__ import annotations

from collections.abc import Iterable

from .state import GameState

READY_PROGRESS = 1.0


def _is_completed(progress: float | None) -> bool:
    """``None`` keeps the legacy meaning "this entity has no completion clock": ready."""
    return progress is None or progress >= READY_PROGRESS


def ready_owned_type_refs(state: GameState) -> set[str]:
    """``type_ref`` of our completed units and buildings (owner 0, progress None or >= 1)."""
    refs: set[str] = set()
    for unit in state.units:
        if unit.owner == 0 and _is_completed(unit.progress):
            refs.add(unit.type_ref)
    for building in state.buildings:
        if building.owner == 0 and _is_completed(building.progress):
            refs.add(building.type_ref)
    return refs


def missing_required_refs(state: GameState, required: Iterable[str]) -> list[str]:
    """Return the unsatisfied entries of ``required`` in their original order.

    A requirement is satisfied by a completed own unit/building of that type, or by a
    completed upgrade id in ``state.upgrades`` (for example ``protoss/warp_gate_research``).
    """
    satisfied = ready_owned_type_refs(state) | set(state.upgrades)
    return [ref for ref in required if ref not in satisfied]
