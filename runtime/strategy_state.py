"""Runtime state of one Flow strategy instance, plus reload parameter semantics.

Extracted from ``runtime/executor.py`` to keep that module inside its size budget; the
state object is also what recovery/tests need without importing the executor itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from flow.ir import FlowIR


@dataclass(slots=True)
class StrategyRuntimeState:
    strategy_instance_id: str
    ir: FlowIR
    active_step_id: str
    step_transition_count: int = 0
    step_entry_count: int = 0
    variables: dict[str, Any] = field(default_factory=dict)
    locals: dict[str, Any] = field(default_factory=dict)
    timers: dict[str, float] = field(default_factory=dict)
    status: str = "RUNNING"
    last_exit: dict[str, Any] | None = None
    last_action_keys: set[str] = field(default_factory=set)
    last_group_refs: tuple[str, ...] = ()
    strategy_start_time: float | None = None
    step_start_time: float | None = None
    edge_iterations: dict[tuple[str, str, str], int] = field(default_factory=dict)
    # Event names observed during THIS strategy's life (ADR-0033). Cleared on attach and
    # reload; a branch consumes one with the clear_event action.
    observed_events: set[str] = field(default_factory=set)


def structural_param_changes(old: FlowIR, new: FlowIR) -> set[str]:
    """Changed params that are NOT declared live_editable.

    ParamSpec.live_editable has existed since ADR-0013 and nothing read it, so tweaking a
    troop count and repointing a strategy at another region were treated the same way at
    reload.  The compiler records the hot set in the IR; this makes the declaration mean
    something.  An IR compiled before that (no ``hot_params`` key) declares nothing hot,
    which keeps the old, safe behaviour of resetting on any parameter change.
    """
    hot = set(new.source.get("hot_params") or ())
    changed = {key for key in set(old.params) | set(new.params) if old.params.get(key) != new.params.get(key)}
    return changed - hot
