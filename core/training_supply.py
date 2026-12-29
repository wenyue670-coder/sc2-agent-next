"""T32A: implicit supply recovery for one blocked training request.

When ``train_unit_now`` is blocked by supply, it must not keep asking for an extra provider:
the snapshot may already show a supply structure under construction or an overlord in
production.  This module is the pure planning half of that branch:

* take ``propose_macro``'s own supply candidates (no new candidate generator);
* keep only this race's supply build/train types;
* reuse T20's ``filter_observed_pending_supply`` so observed pending supply is respected.

It touches no pipeline/command/queue state and never submits intents.  The explicit
"build one more supply" contract stays in ``CommandService.build_supply_now`` untouched.
"""

from __future__ import annotations

from game import GameCatalog, GameState
from game.events import Intent
from runtime.macro import MacroConfig, propose_macro, race_supply_types
from runtime.macro_candidates import filter_observed_pending_supply


def implicit_training_supply(
    state: GameState,
    catalog: GameCatalog,
    *,
    race: str,
    worker_target: int,
    army_target: int,
    unavailable_unit_refs: frozenset[str] = frozenset(),
) -> list[Intent]:
    """Supply intents a blocked training request may submit once; empty means wait.

    The returned list is empty both when the snapshot already shows the recovery in flight
    and when no supply candidate is currently executable; the caller reports waiting either
    way instead of promising a submission that did not happen.
    """
    supply_build, supply_train = race_supply_types(race)
    supply_types = {type_ref for type_ref in (supply_build, supply_train) if type_ref}
    candidates = propose_macro(
        state,
        catalog,
        MacroConfig(
            enabled=True,
            race=race,
            worker_target=worker_target,
            army_target=army_target,
            supply_buffer=999,
            unavailable_unit_refs=unavailable_unit_refs,
        ),
    )
    supply_candidates = [
        intent for intent in candidates if intent.kind in {"build", "train"} and intent.type_ref in supply_types
    ]
    return filter_observed_pending_supply(
        state,
        catalog,
        supply_candidates,
        {"supply_build_type": supply_build, "supply_train_type": supply_train},
    )
