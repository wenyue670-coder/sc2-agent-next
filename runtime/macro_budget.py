"""Side-effect-free macro batch scheduling helpers (T18/T19).

``select_macro_intents`` decides which of a batch of macro candidates fit inside the
current per-frame budget.  ``select_auto_batch`` is the automatic-operation entry (T19):
it applies a stable supply-first ordering and a basic executability filter (T08 requires,
producer kind, explicit addon prerequisite) before the same ledger runs.  Both are pure:
they never mutate the ``GameState``, the catalog, the candidate list or the accepted
intents.  The batch is a conservative single-slot model: one action per execution ref and
no reactor parallelism.  Rejected candidates are simply recomputed on the next macro tick;
nothing is queued into the user's MacroQueue.

Cost rules:
- ``train``/``build``/``research`` charge the catalog's **per-order** costs and, for a
  train order, the catalog's per-order ``supply_cost`` (a zergling order is a pair priced
  at 1 supply, T10 - never ``supply_cost * units_per_train``).
- ``morph`` only accepts the building forms the macro actually emits (lair/hive/extractor)
  and charges their catalog mineral/gas cost; a building morph is conservatively budgeted
  with 0 new supply because the supply refund the live game may observe later is not
  available yet in this batch.  Unit morphs/merges are out of scope and rejected.
- The only zero-cost ability accepted is the explicit resource-gathering ``HARVEST_GATHER``; it
  still claims its worker ref.  Unknown kinds, unknown types and unknown paid abilities are
  rejected rather than treated as free: a failed catalog lookup never means "costs 0".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from game.catalog import CatalogEntry, GameCatalog
from game.events import Intent
from game.requirements import missing_required_refs, ready_owned_type_refs
from game.state import BuildingInstance, GameState, UnitInstance

from .tech import addon_ref_for

if TYPE_CHECKING:
    from .macro import MacroConfig

_TRAIN = "train"
_BUILD = "build"
_RESEARCH = "research"
_MORPH = "morph"
_USE_ABILITY = "use_ability"

_SUPPORTED_KINDS = frozenset({_TRAIN, _BUILD, _RESEARCH, _MORPH, _USE_ABILITY})
# Building forms the macro planner actually emits (runtime.macro_candidates).  Unit
# morphs/merges (baneling, archon, ...) are not scheduled by this budgeter.
_MACRO_BUILDING_MORPHS = frozenset({"zerg/lair", "zerg/hive", "zerg/extractor", "terran/orbital_command"})
_ZERO_COST_ABILITIES = frozenset({"HARVEST_GATHER"})
_GAS_BUILDINGS = frozenset({"terran/refinery", "protoss/assimilator", "zerg/extractor"})


@dataclass(slots=True)
class _Ledger:
    minerals: int
    vespene: int
    supply: int
    claimed_refs: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class _CandidateCost:
    execution_ref: str
    minerals: int
    vespene: int
    supply: int


def _entry(catalog: GameCatalog, type_ref: str | None) -> CatalogEntry | None:
    """Resolve a type id; ``None`` means unknown (callers must reject, never assume free)."""
    if not type_ref:
        return None
    try:
        return catalog.resolve(type_ref)
    except KeyError:
        return None


def _entry_cost(entry: CatalogEntry) -> tuple[int, int] | None:
    """Per-order mineral/vespene cost; ``None`` when the catalog entry cannot price it."""
    try:
        costs = entry.costs
        return int(costs["minerals"]), int(costs["vespene"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return None


def _single_ref(intent: Intent) -> str | None:
    refs = tuple(intent.unit_refs or ())
    if len(refs) != 1:
        return None
    ref = refs[0]
    return ref if isinstance(ref, str) and ref else None


def _candidate_cost(intent: Intent, catalog: GameCatalog) -> _CandidateCost | None:
    """Cost of one candidate; ``None`` rejects it outright (unknown kind/type/ability)."""
    if intent.kind not in _SUPPORTED_KINDS:
        return None
    ref = _single_ref(intent)
    if ref is None:
        return None
    if intent.kind == _USE_ABILITY:
        ability = (intent.params or {}).get("ability")
        target = intent.target
        if ability not in _ZERO_COST_ABILITIES:
            return None
        if not isinstance(target, str) or not target:
            return None
        return _CandidateCost(ref, 0, 0, 0)
    entry = _entry(catalog, intent.type_ref)
    if entry is None:
        return None
    if intent.kind == _MORPH:
        if intent.type_ref not in _MACRO_BUILDING_MORPHS or entry.kind != "structure":
            return None
        cost = _entry_cost(entry)
        if cost is None:
            return None
        return _CandidateCost(ref, cost[0], cost[1], 0)
    cost = _entry_cost(entry)
    if cost is None:
        return None
    supply = 0
    if intent.kind == _TRAIN:
        if entry.supply_cost is None:
            return None
        try:
            supply = int(entry.supply_cost)
        except (TypeError, ValueError):
            return None
    return _CandidateCost(ref, cost[0], cost[1], supply)


def _ready_own_ref(
    ref: str,
    own_units: dict[str, UnitInstance],
    own_buildings: dict[str, BuildingInstance],
) -> bool:
    if ref in own_units:
        return True
    building = own_buildings.get(ref)
    if building is None:
        return False
    return building.progress is None or building.progress >= 1.0


def _own_entity_type(state: GameState, ref: str) -> str | None:
    """Catalog type of an own unit/building by ref; ``None`` when the ref is not ours."""
    for unit in state.units:
        if unit.owner == 0 and unit.unit_ref == ref:
            return unit.type_ref
    for building in state.buildings:
        if building.owner == 0 and building.building_ref == ref:
            return building.type_ref
    return None


def _gas_order_observed(candidate: Intent, state: GameState, entry: CatalogEntry) -> bool:
    """A worker may already be en route before its gas structure appears in the snapshot."""
    if candidate.type_ref not in _GAS_BUILDINGS or not isinstance(candidate.target, str):
        return False
    ability = entry.production_ability
    if not ability:
        return False
    for worker in state.units:
        if worker.owner != 0 or worker.type_ref not in entry.produced_by:
            continue
        for order in worker.orders:
            target = order.get("target_tag")
            if target is None:
                target = order.get("target")
            if str(order.get("ability", "")).upper() == ability.upper() and str(target) == candidate.target:
                return True
    return False


def _candidate_executable(candidate: Intent, state: GameState, catalog: GameCatalog) -> bool:
    """Basic pre-budget executability, independent of resources and order.

    The ledger re-checks ownership/readiness of the execution ref; this filter removes
    candidates the race model already knows cannot run yet: unknown kinds/types, T08
    ``requires`` facts (also satisfied by upgrades), a producer whose catalog
    ``produced_by`` excludes the execution ref's type, a research source outside
    ``researched_from``, an explicit addon prerequisite (``addon_ref_for``), and building
    morphs whose ``morphs_from`` parent does not match.  Power/creep/tech-lab parent
    bindings stay explicitly unmodelled here.
    """
    if candidate.kind == _USE_ABILITY:
        # The ledger validates the exact ability/target/worker; no catalog prerequisites.
        return True
    if candidate.kind not in _SUPPORTED_KINDS:
        return False
    execution_ref = _single_ref(candidate)
    if execution_ref is None:
        return False
    entry = _entry(catalog, candidate.type_ref)
    if entry is None:
        return False
    execution_type = _own_entity_type(state, execution_ref)
    if execution_type is None:
        return False
    ready_refs = ready_owned_type_refs(state)
    requires = tuple(getattr(entry, "requires", ()) or ())
    if candidate.kind in {_TRAIN, _BUILD, _RESEARCH, _MORPH} and missing_required_refs(state, requires):
        return False
    if candidate.kind in {_BUILD, _MORPH} and _gas_order_observed(candidate, state, entry):
        return False
    if candidate.kind == _TRAIN:
        if entry.produced_by and execution_type not in entry.produced_by:
            return False
        addon = addon_ref_for(catalog, str(entry.id))
        return addon is None or addon in ready_refs
    if candidate.kind == _BUILD:
        return not entry.produced_by or execution_type in entry.produced_by
    if candidate.kind == _RESEARCH:
        sources = tuple(getattr(entry, "researched_from", ()) or ())
        if (candidate.reason or "").startswith("arms_") and candidate.type_ref in {
            "terran/stimpack",
            "terran/combat_shield",
        }:
            return execution_type == "terran/barracks_tech_lab"
        return execution_type in sources
    if candidate.kind == _MORPH:
        parent = getattr(entry, "morphs_from", None)
        return parent is None or execution_type == parent
    return False


def _supply_first_order(
    candidates: list[Intent],
    supply_types: frozenset[str],
    supply_tight: bool,
) -> list[Intent]:
    """Stable partition: this race's supply-provider candidates first when supply is tight."""
    if not supply_tight or not supply_types:
        return list(candidates)
    supply = [candidate for candidate in candidates if candidate.type_ref in supply_types]
    return supply + [candidate for candidate in candidates if candidate.type_ref not in supply_types]


def select_auto_batch(
    state: GameState,
    catalog: GameCatalog,
    config: MacroConfig,
    candidates: list[Intent],
    supply_types: frozenset[str],
) -> list[Intent]:
    """Automatic-operation batch: supply-first order, executable filter, then budget.

    The candidate list keeps its frozen semantics; only the automatic scheduler reorders,
    filters and budgets a copy of it.  Nothing is queued for a later frame here - a
    rejected candidate is simply recomputed from the next observed state.
    """
    player = state.players.get(0)
    if player is None or not candidates:
        return []
    supply_tight = int(player.supply_cap) - int(player.supply_used) <= int(config.supply_buffer)
    ordered = _supply_first_order(candidates, supply_types, supply_tight)
    executable = [candidate for candidate in ordered if _candidate_executable(candidate, state, catalog)]
    return select_macro_intents(state, catalog, executable)


def select_macro_intents(
    state: GameState,
    catalog: GameCatalog,
    candidates: list[Intent],
) -> list[Intent]:
    """Return the candidates that fit the current batch budget, preserving input order.

    The function is deterministic and read-only: rejected candidates consume neither
    resources nor their execution ref, so a later candidate can still use either.
    """
    player = state.players.get(0)
    if player is None:
        return []
    ledger = _Ledger(
        minerals=int(player.minerals),
        vespene=int(player.vespene),
        # Consumable NEW supply is what this batch may still spend.  An over-cap snapshot
        # (used > cap, e.g. 16/14 after losing a depot) is a legal observation and must not
        # turn the budget negative: zero-supply recovery orders (depot/pylon/overlord,
        # research, building morph, gas harvest) must still be issuable to climb back out.
        supply=max(0, int(player.supply_cap) - int(player.supply_used)),
    )
    own_units = {u.unit_ref: u for u in state.units if u.owner == 0}
    own_buildings = {b.building_ref: b for b in state.buildings if b.owner == 0}

    accepted: list[Intent] = []
    for candidate in candidates:
        cost = _candidate_cost(candidate, catalog)
        if cost is None:
            continue
        if cost.execution_ref in ledger.claimed_refs:
            continue
        if not _ready_own_ref(cost.execution_ref, own_units, own_buildings):
            continue
        if cost.minerals > ledger.minerals or cost.vespene > ledger.vespene or cost.supply > ledger.supply:
            continue
        # Whole item fits: only now is anything deducted or claimed.
        ledger.minerals -= cost.minerals
        ledger.vespene -= cost.vespene
        ledger.supply -= cost.supply
        ledger.claimed_refs.add(cost.execution_ref)
        accepted.append(candidate)
    return accepted
