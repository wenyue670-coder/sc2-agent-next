"""Macro candidate generation, extracted from ``runtime.macro`` (T16, pure relocation).

The caller passes the race-specific type table in; this module never imports
``runtime.macro`` at runtime (that would be an import cycle).  ``MacroConfig`` is only
needed for the annotation, so it is imported under ``TYPE_CHECKING`` with postponed
annotations.  Behaviour and intent order must stay identical to the old ``plan_macro``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from game.catalog import GameCatalog
from game.events import Intent
from game.state import GameState

from .infantry_production import depot_covered, infantry_slots
from .macro_utils import _build_near, _building_center, _can_afford, _is_idle, _mineral_cost, automatic_worker_available
from .mineral_workers import idle_mineral_orders

if TYPE_CHECKING:
    from .macro import MacroConfig


def collect_macro_candidates(
    state: GameState,
    catalog: GameCatalog,
    config: MacroConfig,
    types: dict[str, object],
    *,
    automatic: bool = False,
) -> list[Intent]:
    """Build the macro intents from the live state and a caller-supplied race type table."""
    worker_type = types["worker_type"]
    assert isinstance(worker_type, str)
    army_type = types["army_type"]
    assert isinstance(army_type, str)
    support_army_type = types["support_army_type"]
    assert isinstance(support_army_type, str)
    town_hall_types = types["town_hall_types"]
    assert isinstance(town_hall_types, set)
    town_hall_build_type = types["town_hall_build_type"]
    assert isinstance(town_hall_build_type, str)
    army_producers = types["army_producers"]
    assert isinstance(army_producers, set)
    support_army_producers = types["support_army_producers"]
    assert isinstance(support_army_producers, set)
    production_building_type = types["production_building_type"]
    assert isinstance(production_building_type, str)
    tech_buildings = types["tech_buildings"]
    assert isinstance(tech_buildings, list)
    research_upgrades = types["research_upgrades"]
    assert isinstance(research_upgrades, list)
    morph_sequence = types.get("morph_sequence")
    assert morph_sequence is None or isinstance(morph_sequence, list)
    supply_build_type = types["supply_build_type"]
    assert supply_build_type is None or isinstance(supply_build_type, str)
    supply_train_type = types["supply_train_type"]
    assert supply_train_type is None or isinstance(supply_train_type, str)
    gas_building_type = types.get("gas_building_type")
    assert gas_building_type is None or isinstance(gas_building_type, str)

    player = state.players.get(0)
    if player is None:
        return []

    units = [u for u in state.units if u.owner == 0]
    workers = [u for u in units if u.type_ref == worker_type]
    army = [u for u in units if u.type_ref == army_type]
    support_army = [u for u in units if u.type_ref == support_army_type]
    townhalls = [b for b in state.buildings if b.owner == 0 and b.type_ref in town_hall_types]
    army_buildings = [b for b in state.buildings if b.owner == 0 and b.type_ref in army_producers]
    support_buildings = [b for b in state.buildings if b.owner == 0 and b.type_ref in support_army_producers]
    production_buildings = [b for b in state.buildings if b.owner == 0 and b.type_ref == production_building_type]
    geysers = [u for u in state.units if u.owner == -1 and u.type_ref == "neutral/vespene_geyser"]
    gas_buildings = [b for b in state.buildings if b.owner == 0 and b.type_ref == gas_building_type]

    intents: list[Intent] = []
    # Control remains in the world: taken units still count above.  Only executor picks
    # exclude the refs the caller currently leases to the player.
    available_workers = [w for w in workers if w.unit_ref not in config.unavailable_unit_refs]
    if automatic:
        available_workers = [w for w in available_workers if automatic_worker_available(w)]
    idle_workers = [w for w in available_workers if not w.orders]
    # Explicit build commands set min_workers=0, so allow a busy worker.
    worker_pool = idle_workers or available_workers

    # Gas. Without it vespene is zero forever: stalkers, roaches and medivacs can never be
    # trained, and both protoss and zerg sit there mining minerals with nothing to spend
    # them on. The whole plan below assumes it exists.
    if (
        not config.mineral_only
        and gas_building_type is not None
        and townhalls
        and geysers
        and len(gas_buildings) < 1
        and len(workers) >= config.min_workers_for_production
        and worker_pool
        and player.minerals >= _mineral_cost(catalog, gas_building_type)
    ):
        # The NEAREST geyser to the main, not the first one in snapshot order. The live
        # match complained: with two gas patches right next to the base, the macro picked a
        # geyser across the map because geysers[0] is arbitrary.
        main_center = _building_center(townhalls[0])
        geyser = min(geysers, key=lambda g: g.pos.distance(main_center))
        # Zerg morphs a drone into the extractor (the drone is consumed); the others build.
        if gas_building_type.startswith("zerg/"):
            morph_drone = min(available_workers, key=lambda w: w.pos.distance(geyser.pos))
            intents.append(
                Intent(
                    kind="morph",
                    type_ref=gas_building_type,
                    unit_refs=(morph_drone.unit_ref,),
                    target=geyser.unit_ref,
                    reason="macro_gas",
                )
            )
        else:
            intents.append(
                Intent(
                    kind="build",
                    type_ref=gas_building_type,
                    unit_refs=(worker_pool[0].unit_ref,),
                    target=geyser.unit_ref,
                    reason="macro_gas",
                )
            )

    # Put miners on a finished gas building. Only idle workers are taken, and only when
    # the building reports room: HARVEST_GATHER on an already-occupied refinery is how a
    # worker gets bounced back to minerals.
    if not config.mineral_only and gas_buildings and len(workers) >= config.min_workers_for_production:
        refinery = next((b for b in gas_buildings if (b.progress or 0.0) >= 1.0), None)
        if refinery is not None:
            # HARVEST_GATHER is the ability for BOTH mineral and gas mining; only an order
            # whose target is this refinery counts as "already on gas".
            assigned = [
                w
                for w in workers
                if any(
                    "HARVEST_GATHER" in str(o.get("ability", "")) and str(o.get("target", "")) == refinery.building_ref
                    for o in w.orders
                )
            ]
            gas_miners_needed = max(0, config.gas_miners - len(assigned))
            if gas_miners_needed > 0 and refinery.assigned_harvesters >= 0:
                gas_miners_needed = min(
                    gas_miners_needed, max(0, refinery.ideal_harvesters - refinery.assigned_harvesters)
                )
            # Workers are mining when the refinery finishes; "idle" is the one state a real
            # worker is never in, and the idle-worker gate is exactly what starved supply
            # builds before. Pick from all workers, excluding those already on gas.
            already_mining_gas = {u.unit_ref for u in assigned}
            candidates = [w for w in available_workers if w.unit_ref not in already_mining_gas]
            for miner in candidates[:gas_miners_needed]:
                intents.append(
                    Intent(
                        kind="use_ability",
                        unit_refs=(miner.unit_ref,),
                        params={"ability": "HARVEST_GATHER"},
                        target=refinery.building_ref,
                        reason="macro_gas",
                    )
                )

    # Production buildings.
    if (
        len(production_buildings) < config.production_building_target
        and len(workers) >= config.min_workers_for_production
        and player.minerals >= _mineral_cost(catalog, production_building_type)
        and townhalls
        and worker_pool
    ):
        intents.append(_build_near(production_building_type, townhalls[0], worker_pool[0]))

    # Tech buildings in order (only after the first production building exists).
    if not config.mineral_only and production_buildings and state.game_time >= config.tech_start_time:
        existing_building_types = {b.type_ref for b in state.buildings if b.owner == 0}
        for tech in tech_buildings:
            if tech in existing_building_types:
                continue
            if player.minerals >= _mineral_cost(catalog, tech) and townhalls and worker_pool:
                intents.append(_build_near(tech, townhalls[0], worker_pool[0]))
            break  # only build the first missing tech in order

    # Expansion. When the caller explicitly asks to expand (min_workers=0),
    # allow using a busy worker so the command has visible effect.
    worker_pool = idle_workers or available_workers
    if (
        state.game_time >= config.expand_start_time
        and len(townhalls) < config.expansion_target
        and len(workers) >= config.expansion_min_workers
        and player.minerals >= _mineral_cost(catalog, town_hall_build_type)
        and townhalls
        and worker_pool
    ):
        intents.append(_build_near(town_hall_build_type, townhalls[0], worker_pool[0]))

    # Train workers from an idle town hall.
    idle_townhalls = [b for b in townhalls if _is_idle(b)]
    if (
        len(workers) < config.worker_target
        and player.supply_used < player.supply_cap
        and player.minerals >= _mineral_cost(catalog, worker_type)
        and idle_townhalls
    ):
        intents.append(
            Intent(
                kind="train",
                type_ref=worker_type,
                unit_refs=(idle_townhalls[0].building_ref,),
                reason="macro",
            )
        )

    # Train primary army.
    idle_army_buildings = [b for b in army_buildings if _is_idle(b)]
    selected_producers = (
        infantry_slots(army_buildings, len(army), config.army_target)
        if config.adaptive_training
        else idle_army_buildings[:1]
    )
    if len(army) < config.army_target and player.minerals >= _mineral_cost(catalog, army_type):
        for producer in selected_producers:
            intents.append(Intent(kind="train", type_ref=army_type, unit_refs=(producer.building_ref,), reason="macro"))

    # Train support army.
    idle_support_buildings = [b for b in support_buildings if _is_idle(b)]
    if (
        config.support_army_target > 0
        and len(support_army) < config.support_army_target
        and player.minerals >= _mineral_cost(catalog, support_army_type)
        and idle_support_buildings
    ):
        intents.append(
            Intent(
                kind="train",
                type_ref=support_army_type,
                unit_refs=(idle_support_buildings[0].building_ref,),
                reason="macro",
            )
        )

    # Research key upgrades.
    if not config.mineral_only and state.game_time >= config.research_start_time:
        for upgrade_ref in research_upgrades:
            if upgrade_ref in state.upgrades:
                continue
            try:
                entry = catalog.resolve(upgrade_ref)
                researched_from = set(entry.researched_from)
            except KeyError:
                continue
            research_buildings = [
                b for b in state.buildings if b.owner == 0 and b.type_ref in researched_from and _is_idle(b)
            ]
            if research_buildings and player.minerals >= _mineral_cost(catalog, upgrade_ref):
                intents.append(
                    Intent(
                        kind="research",
                        type_ref=upgrade_ref,
                        unit_refs=(research_buildings[0].building_ref,),
                        reason="macro",
                    )
                )
                break  # one research at a time——但只有真的排上了才停，否则后面的科技永远轮不到

    # Morph sequence (Zerg lair/hive).
    if morph_sequence and state.game_time >= config.tech_start_time:
        existing_building_types = {b.type_ref for b in state.buildings if b.owner == 0}
        for target, source in morph_sequence:
            if target in existing_building_types:
                continue
            sources = [b for b in state.buildings if b.owner == 0 and b.type_ref == source and _is_idle(b)]
            if sources and _can_afford(catalog, player, target):
                intents.append(
                    Intent(
                        kind="morph",
                        type_ref=target,
                        unit_refs=(sources[0].building_ref,),
                        reason="macro",
                    )
                )
            break  # only morph the first missing stage

    # The same-frame native facts refine executor choice; all workers still count above.
    supply_workers = [w for w in available_workers if not w.flags & {"harvest_exit_obstructed", "construction_busy"}]
    worker_pool = [w for w in supply_workers if not w.orders] or supply_workers
    if any("builder_start_observed" in w.flags for w in worker_pool):
        worker_pool = sorted(worker_pool, key=lambda w: w.unit_ref)
    supply_left = player.supply_cap - player.supply_used
    if supply_left <= config.supply_buffer:
        if supply_train_type and townhalls and player.minerals >= _mineral_cost(catalog, supply_train_type):
            intents.append(
                Intent(
                    kind="train",
                    type_ref=supply_train_type,
                    unit_refs=(townhalls[0].building_ref,),
                    reason="macro",
                )
            )
        elif (
            supply_build_type
            and townhalls
            and worker_pool
            and player.minerals >= _mineral_cost(catalog, supply_build_type)
        ):
            # Mining workers must also be eligible when the base has no idle builder.
            builder, anchor = worker_pool[0], townhalls[0]
            if automatic and supply_build_type == "terran/supply_depot" and len(townhalls) > 1:
                # Native observation order may alternate between bases each tick.
                ready = [
                    h for h in townhalls if (h.progress is None or h.progress >= 1) and h.placement.center is not None
                ]
                if ready:
                    anchor = min(ready, key=lambda h: builder.pos.distance(_building_center(h)))
            intents.append(_build_near(supply_build_type, anchor, builder))

    if config.mineral_only:
        intents.extend(idle_mineral_orders(state, idle_workers, townhalls))
    return intents


def _queue_entry_refs(item: object) -> tuple[str, ...]:
    """Queue entries come as a plain ref string or a dict with type_ref/unit/ability."""
    if isinstance(item, str):
        return (item,) if item else ()
    if isinstance(item, dict):
        refs: list[str] = []
        for key in ("type_ref", "unit", "ability"):
            value = item.get(key)
            if isinstance(value, str) and value:
                refs.append(value)
        return tuple(refs)
    return ()


def _supply_unit_queued(state: GameState, catalog: GameCatalog, supply_train: str) -> bool:
    """True when an OWN production queue already contains the race's supply unit."""
    try:
        entry = catalog.resolve(supply_train)
    except KeyError:
        return False
    accepted = {supply_train}
    if entry.production_ability:
        accepted.add(entry.production_ability)
    upper = {value.upper() for value in accepted}
    for building in state.buildings:
        if building.owner != 0:
            continue
        for item in building.production.get("queue", ()):
            for ref in _queue_entry_refs(item):
                if ref in accepted or ref.upper() in upper:
                    return True
    return False


def filter_observed_pending_supply(
    state: GameState,
    catalog: GameCatalog,
    candidates: list[Intent],
    types: dict[str, object],
    buffer: int = 0,
) -> list[Intent]:
    """Prevent duplicate automatic supply, allowing a bounded overlap for high demand."""
    supply_build = types.get("supply_build_type")
    pending_build = (
        supply_build if isinstance(supply_build, str) and depot_covered(state, supply_build, buffer) else None
    )
    supply_train = types.get("supply_train_type")
    pending_train = (
        supply_train if isinstance(supply_train, str) and _supply_unit_queued(state, catalog, supply_train) else None
    )
    if pending_build is None and pending_train is None:
        return list(candidates)
    filtered: list[Intent] = []
    for candidate in candidates:
        if pending_build is not None and candidate.kind == "build" and candidate.type_ref == pending_build:
            continue
        if pending_train is not None and candidate.kind == "train" and candidate.type_ref == pending_train:
            continue
        filtered.append(candidate)
    return filtered
