"""Deterministic economy/production projection (ADR-0003).

V1 uses a fixed 1-second simulation step.  The output is a queryable
``Projection`` over absolute game time.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field

from game import (
    BuildingInstance,
    CatalogEntry,
    GameCatalog,
    GameState,
    GridPos,
    Placement,
    PlayerState,
    Point2,
    UnitInstance,
)
from game.completeness import ensure_complete
from mechanics.base import RaceMechanics

from .supply import has_pending_supply, supply_provider_for_race


class ProductionModule(BaseModel):
    instance_id: str
    module_ref: str
    version: int = 1
    params: dict[str, Any] = Field(default_factory=dict)


class ProductionSpec(BaseModel):
    modules: list[ProductionModule] = Field(default_factory=list)


class ProjectionEvent(BaseModel):
    time: float
    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)


@dataclass(slots=True)
class Projection:
    """Queryable projection over absolute game time."""

    states: list[GameState]
    events: list[ProjectionEvent]
    start_time: float
    horizon: float
    step: float = 1.0

    def state(self, t: float) -> GameState:
        if t < self.start_time:
            raise ValueError("t before projection start")
        chosen = self.states[0]
        for s in self.states:
            if s.game_time <= t:
                chosen = s
            else:
                break
        return chosen

    def when_affordable(
        self,
        type_id: str,
        after: float | None = None,
        catalog: GameCatalog | None = None,
        mechanics: RaceMechanics | None = None,
    ) -> float:
        after = self.start_time if after is None else after
        for s in self.states:
            if s.game_time < after:
                continue
            if catalog is not None:
                try:
                    entry = catalog.resolve(type_id)
                except KeyError:
                    return float("inf")
                player = s.players.get(0)
                if (
                    player is not None
                    and player.minerals >= entry.costs.get("minerals", 0)
                    and player.vespene >= entry.costs.get("vespene", 0)
                ):
                    return s.game_time
            else:
                return s.game_time
        return float("inf")

    def curve(self, field_name: str = "minerals", after: float | None = None) -> list[tuple[float, Any]]:
        after = self.start_time if after is None else after
        out = []
        for s in self.states:
            if s.game_time >= after:
                player = s.players.get(0)
                value = getattr(player, field_name) if player is not None else None
                out.append((s.game_time, value))
        return out

    def first(self, condition: Callable[[GameState], bool], after: float | None = None) -> float | None:
        after = self.start_time if after is None else after
        for s in self.states:
            if s.game_time >= after and condition(s):
                return s.game_time
        return None

    def warnings(self, after: float | None = None, horizon: float = 60.0) -> list[str]:
        """Things a reader must know before trusting this projection.

        Includes named model gaps (ADR-0036): where the model knows it is wrong, that is a
        warning - not something to hide behind a confident-looking number.
        """
        after = self.start_time if after is None else after
        out: list[str] = []
        blocked_prev = False
        for s in self.states:
            if s.game_time < after or s.game_time > after + horizon:
                continue
            player = s.players.get(0)
            blocked = player is not None and player.supply_cap > 0 and player.supply_used >= player.supply_cap
            if blocked and not blocked_prev:
                out.append(f"supply blocked at {s.game_time:.1f}")
            blocked_prev = blocked
        for event in self.events:
            if event.kind != "model_gap":
                continue
            if event.time < after or event.time > after + horizon:
                continue
            out.append(f"model gap: {event.payload.get('gap', 'unknown')} (at {event.time:.1f})")
        return out

    def duration(self, condition: Callable[[GameState], bool], after: float | None = None) -> float:
        after = self.start_time if after is None else after
        start = self.first(condition, after=after)
        if start is None:
            return float("inf")
        end = self.first(lambda s: not condition(s), after=start)
        if end is None:
            end = self.states[-1].game_time
        return end - start


@dataclass(slots=True)
class _SimState:
    seq: int
    game_time: float
    tick: int
    players: dict[int, PlayerState]
    units: list[UnitInstance]
    buildings: list[BuildingInstance]
    map_layers: Any = None
    # Upgrades are part of the state the model reasons about (warp gate research, ADR-0036).
    # They used to be dropped on the way in, so every mechanics question about tech was
    # answered against an empty tuple.
    upgrades: tuple[str, ...] = ()
    # --- ADR-0036 bookkeeping ---
    # Income accrues fractionally; PlayerState carries ints, so the remainder is carried over
    # instead of being truncated to zero every second.
    mineral_carry: float = 0.0
    vespene_carry: float = 0.0
    # building_ref -> seconds already spent on that building's queue head.
    train_elapsed: dict[str, float] = field(default_factory=dict)
    # Race-specific production resources (zerg larva). Only mechanics knows the keys.
    race_resources: dict[str, float] = field(default_factory=dict)

    def to_game_state(self) -> GameState:
        return GameState(
            seq=self.seq,
            game_time=self.game_time,
            tick=self.tick,
            players=dict(self.players),
            units=tuple(self.units),
            buildings=tuple(self.buildings),
            map_layers=self.map_layers or {},
            upgrades=self.upgrades,
        )


def _to_sim(state: GameState) -> _SimState:
    return _SimState(
        seq=state.seq,
        game_time=state.game_time,
        tick=state.tick,
        players=dict(state.players),
        units=list(state.units),
        buildings=list(state.buildings),
        map_layers=state.map_layers,
        upgrades=tuple(getattr(state, "upgrades", ()) or ()),
    )


def _update_player(
    sim: _SimState,
    *,
    minerals: int = 0,
    vespene: int = 0,
    supply_used: int = 0,
    supply_cap: int = 0,
) -> None:
    """Apply deltas to player 0.  PlayerState is frozen, so this rebuilds it."""
    player = sim.players.get(0)
    if player is None:
        return
    sim.players[0] = PlayerState(
        player_id=player.player_id,
        race=player.race,
        minerals=player.minerals + minerals,
        vespene=player.vespene + vespene,
        supply_used=player.supply_used + supply_used,
        supply_cap=player.supply_cap + supply_cap,
    )


def _replace_building(sim: _SimState, building: BuildingInstance) -> None:
    for i, old in enumerate(sim.buildings):
        if old.building_ref == building.building_ref:
            sim.buildings[i] = building
            break


def _with_queue(building: BuildingInstance, queue: list[Any]) -> BuildingInstance:
    return BuildingInstance(
        building_ref=building.building_ref,
        type_ref=building.type_ref,
        owner=building.owner,
        placement=building.placement,
        hp=building.hp,
        hp_max=building.hp_max,
        progress=building.progress,
        production={"queue": tuple(queue)},
        flags=building.flags,
    )


def _accrue_income(
    sim: _SimState,
    frame: GameState,
    mechanics: RaceMechanics,
    catalog: GameCatalog | None,
    dt: float,
) -> None:
    """Add gathered resources for one step (ADR-0036 section 2).

    Without this the projection's economy could only shrink, which made every downstream answer
    (when_affordable, the cockpit's projection curve, the submission gate's simulate) wrong in
    the same direction.
    """
    if catalog is None or sim.players.get(0) is None:
        return
    mineral_rate, vespene_rate = mechanics.income_per_second(frame, catalog)
    sim.mineral_carry += mineral_rate * dt
    sim.vespene_carry += vespene_rate * dt
    gained_minerals = int(sim.mineral_carry)
    gained_vespene = int(sim.vespene_carry)
    if not gained_minerals and not gained_vespene:
        return
    sim.mineral_carry -= gained_minerals
    sim.vespene_carry -= gained_vespene
    _update_player(sim, minerals=gained_minerals, vespene=gained_vespene)


def _queue_head_ref(item: Any) -> str:
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        for key in ("type_ref", "unit", "ability"):
            value = item.get(key)
            if isinstance(value, str) and value:
                return value
    return ""


def _resolve_queue_entry(catalog: GameCatalog, item: Any) -> CatalogEntry | None:
    """Resolve a production-queue entry to a catalog entry.

    The projection queues stable ids, but a live snapshot can carry the game's own ability name
    (BARRACKSTRAIN_MARINE).  The catalog already records production_ability, so resolve through
    it instead of guessing or silently dropping real in-flight production.
    """
    ref = _queue_head_ref(item)
    if not ref:
        return None
    try:
        return catalog.resolve(ref)
    except KeyError:
        pass
    needle = ref.upper()
    for entry in catalog.units:
        if entry.production_ability and entry.production_ability.upper() == needle:
            return entry
    return None


def _spawn_unit(sim: _SimState, entry: CatalogEntry, catalog: GameCatalog | None, index: int) -> None:
    sim.units.append(
        UnitInstance(
            unit_ref=f"{entry.id}-{sim.seq}-{len(sim.units)}-{index}",
            type_ref=entry.id,
            owner=0,
            pos=_type_pos(sim, entry, catalog),
            hp=50.0,
            hp_max=50.0,
        )
    )


def _advance_training(
    sim: _SimState,
    mechanics: RaceMechanics,
    catalog: GameCatalog | None,
    events: list[ProjectionEvent],
    t: float,
    dt: float = 1.0,
) -> None:
    """Advance each producer's queue head and finish it only once build_time has elapsed.

    Before ADR-0036 the queue popped one entry per simulated second, so an 18-second marine
    finished in one second and a five-marine plan looked six seconds long instead of ninety.
    """
    if catalog is None:
        return
    # One snapshot per step, built lazily. to_game_state() copies every unit and building,
    # so calling it per producer turned a free build_time lookup into an O(units) copy on
    # every producer of every simulated second. production_time only reads upgrades, which
    # nothing in this loop changes, so one snapshot for the whole step is also correct.
    frame: GameState | None = None
    for building in list(sim.buildings):
        if building.owner != 0:
            # Enemy production is observed state: never advance it or spawn our units from it.
            continue
        queue = list(building.production.get("queue", ()))
        if not queue:
            sim.train_elapsed.pop(building.building_ref, None)
            continue
        if building.progress is not None and building.progress < 1.0:
            # A structure still under construction cannot train.
            continue
        entry = _resolve_queue_entry(catalog, queue[0])
        if entry is None:
            # Unresolvable entry: drop it instead of blocking this producer forever, and say so.
            dropped = _queue_head_ref(queue[0]) or "?"
            queue.pop(0)
            _replace_building(sim, _with_queue(building, queue))
            sim.train_elapsed[building.building_ref] = 0.0
            events.append(ProjectionEvent(time=t, kind="queue_entry_unknown", payload={"entry": dropped}))
            continue
        elapsed = sim.train_elapsed.get(building.building_ref, 0.0) + dt
        if frame is None:
            frame = sim.to_game_state()
        needed = max(0.0, mechanics.production_time(entry, frame, catalog))
        if elapsed < needed:
            sim.train_elapsed[building.building_ref] = elapsed
            continue
        sim.train_elapsed[building.building_ref] = 0.0
        queue.pop(0)
        _replace_building(sim, _with_queue(building, queue))
        count = max(1, mechanics.units_per_train(entry))
        for index in range(count):
            _spawn_unit(sim, entry, catalog, index)
        # A unit that provides supply (zerg overlord) raises the cap when it finishes; the
        # supply it costs was charged when the order started, so this is the other half.
        provided = int(mechanics.supply_provided(entry))
        if provided > 0:
            _update_player(sim, supply_cap=provided * count)
        # Supply was charged when training started (ADR-0036 section 3): it is not charged again.
        events.append(ProjectionEvent(time=t, kind="unit_trained", payload={"type_ref": entry.id, "count": count}))


def simulate(
    initial_state: GameState,
    projection_spec: ProductionSpec | list[ProductionModule] | None,
    mechanics: RaceMechanics,
    horizon: float,
    catalog: GameCatalog | None = None,
) -> Projection:
    """Run deterministic projection.

    `projection_spec` may be a `ProductionSpec` or a list of modules.

    Every race-dependent question (may this train, may this be built, how long does it take,
    what does the economy earn, what does training consume) is answered by `mechanics`:
    ADR-0036 makes that the single entry point for race knowledge, because this function used to
    demand a `RaceMechanics` and then never call it.
    """
    ensure_complete(initial_state, consumer="planner")

    spec = projection_spec
    if isinstance(spec, list):
        spec = ProductionSpec(modules=spec)
    if spec is None:
        spec = ProductionSpec()

    sim = _to_sim(initial_state)
    if catalog is not None:
        # Race resources the live game already holds (zerg larvae). Assuming zero made the
        # projection quietly pessimistic instead of merely approximate (ADR-0036).
        sim.race_resources.update(mechanics.initial_production_resources(initial_state, catalog))
    events: list[ProjectionEvent] = []
    states: list[GameState] = [initial_state]
    reported_gaps: set[str] = set()
    t = initial_state.game_time
    deadline = t + horizon

    while t < deadline and len(states) < 10_000:
        # Income and decisions for this step read the state as it was at the step boundary.
        frame = sim.to_game_state()
        t = round(t + 1.0, 6)
        sim.game_time = t
        sim.seq += 1
        sim.tick = sim.seq

        _accrue_income(sim, frame, mechanics, catalog, 1.0)
        if catalog is not None:
            mechanics.advance_production_resources(frame, catalog, sim.race_resources, 1.0)
            for gap in mechanics.model_gaps(frame, catalog):
                if gap not in reported_gaps:
                    reported_gaps.add(gap)
                    events.append(ProjectionEvent(time=t, kind="model_gap", payload={"gap": gap}))

        # Advance building progress (our buildings only; enemy ones stay as observed).
        new_buildings: list[BuildingInstance] = []
        for b in sim.buildings:
            if b.owner == 0 and b.progress is not None and b.progress < 1.0:
                bt = _build_time_for(b.type_ref, mechanics, catalog)
                progress = min(1.0, b.progress + 1.0 / max(1.0, bt))
                b = BuildingInstance(
                    building_ref=b.building_ref,
                    type_ref=b.type_ref,
                    owner=b.owner,
                    placement=b.placement,
                    hp=b.hp,
                    hp_max=b.hp_max,
                    progress=progress,
                    production=b.production,
                    flags=b.flags,
                )
                if progress >= 1.0:
                    # Supply arrives when the structure finishes, not when it is ordered: a depot
                    # under construction does not unblock production (ADR-0036 section 3).
                    if catalog is not None:
                        try:
                            finished = catalog.resolve(b.type_ref)
                        except KeyError:
                            finished = None
                        if finished is not None:
                            _update_player(sim, supply_cap=int(mechanics.supply_provided(finished)))
                    events.append(ProjectionEvent(time=t, kind="building_completed", payload={"type_ref": b.type_ref}))
            new_buildings.append(b)
        sim.buildings = new_buildings

        # Complete queued unit production, honouring build_time.
        _advance_training(sim, mechanics, catalog, events, t)

        # Evaluate production policies.
        for module in spec.modules:
            _apply_policy(sim, module, mechanics, catalog, events, t)

        states.append(sim.to_game_state())

    return Projection(states=states, events=events, start_time=initial_state.game_time, horizon=horizon)


def _base_type_refs(catalog: GameCatalog) -> set[str]:
    """Town-hall type ids.

    The catalog's role name is `town_hall` and no entry has ever had a `base` role, so the
    previous lookup matched nothing: trained units were placed at (0,0) and `expand_when` could
    never see an existing base.
    """
    refs: set[str] = set()
    for entry in catalog.buildings:
        if "town_hall" in entry.roles:
            refs.add(entry.id)
    return refs


def _worker_type_for_race(catalog: GameCatalog, race: str) -> str | None:
    for entry in catalog.units:
        if entry.race == race and "worker" in entry.roles:
            return entry.id
    return None


def _base_type_for_race(catalog: GameCatalog, race: str) -> str | None:
    for entry in catalog.buildings:
        if entry.race == race and "town_hall" in entry.roles:
            return entry.id
    return None


def _gas_type_for_race(catalog: GameCatalog, race: str) -> str | None:
    """The race's gas structure (refinery / assimilator / extractor)."""
    for entry in catalog.buildings:
        if entry.race == race and entry.place_on_geyser:
            return entry.id
    return None


def _type_pos(sim: _SimState, unit_type: CatalogEntry, catalog: GameCatalog | None = None) -> Point2:
    base_refs = _base_type_refs(catalog) if catalog is not None else set()
    bases = [b for b in sim.buildings if b.owner == 0 and b.type_ref in base_refs]
    if bases:
        p = bases[0].placement
        if p is not None and p.resolved and p.center is not None:
            return p.center
    return Point2(0.0, 0.0)


def _build_time_for(type_ref: str, mechanics: RaceMechanics | None, catalog: GameCatalog | None) -> float:
    """Seconds for this type, asked through mechanics so a race can override it."""
    if catalog is not None:
        entry: CatalogEntry | None
        try:
            entry = catalog.resolve(type_ref)
        except KeyError:
            entry = None
        if entry is not None:
            if mechanics is not None:
                seconds = mechanics.build_time(entry)
                if seconds > 0:
                    return seconds
            if entry.build_time is not None:
                return entry.build_time
    return 20.0


def _queued_count(sim: _SimState, type_ref: str | None) -> int:
    if not type_ref:
        return 0
    return sum(
        1
        for b in sim.buildings
        if b.owner == 0
        for item in b.production.get("queue", ())
        if _queue_head_ref(item) == type_ref
    )


def _apply_policy(
    sim: _SimState,
    module: ProductionModule,
    mechanics: RaceMechanics,
    catalog: GameCatalog | None,
    events: list[ProjectionEvent],
    t: float,
) -> None:
    if catalog is None:
        return
    params = module.params
    if "keep_workers" in params:
        target = int(params["keep_workers"])
        workers = [u for u in sim.units if u.owner == 0 and _is_worker(catalog, u.type_ref)]
        player0 = sim.players.get(0)
        race = player0.race if player0 is not None else "terran"
        worker_type = _worker_type_for_race(catalog, race)
        # Training now takes real time, so in-flight orders must count or the policy would
        # re-order the same worker every second.
        if worker_type is not None and len(workers) + _queued_count(sim, worker_type) < target:
            _try_train(sim, worker_type, catalog, mechanics, events, t)
    unit_ref = params.get("train_while_affordable")
    limit = int(params.get("limit", 0))
    if unit_ref and limit:
        count = sum(1 for u in sim.units if u.owner == 0 and u.type_ref == unit_ref)
        if count + _queued_count(sim, unit_ref) < limit:
            _try_train(sim, unit_ref, catalog, mechanics, events, t)
    keep_supply = params.get("keep_supply")
    if keep_supply is not None:
        player0 = sim.players.get(0)
        if player0 is not None and player0.supply_cap - player0.supply_used <= int(keep_supply):
            provider = supply_provider_for_race(catalog, player0.race)
            if provider is not None:
                kind, supply_type = provider
                if not has_pending_supply(sim, kind, supply_type, lambda ref: _queued_count(sim, ref)):
                    if kind == "structure":
                        _try_build(sim, supply_type, catalog, mechanics, events, t, None, allow_missing_placement=True)
                    else:
                        _try_train(sim, supply_type, catalog, mechanics, events, t)
    keep_gas = params.get("keep_gas")
    if keep_gas is not None:
        player0 = sim.players.get(0)
        gas_type = _gas_type_for_race(catalog, player0.race) if player0 is not None else None
        if gas_type is not None:
            gas_buildings = [b for b in sim.buildings if b.owner == 0 and b.type_ref == gas_type]
            if len(gas_buildings) < int(keep_gas):
                _try_build(sim, gas_type, catalog, mechanics, events, t, None, allow_missing_placement=True)
    build_type = params.get("build_when")
    if build_type:
        placement = params.get("placement")
        if placement is not None and not _already_building(sim, build_type, placement):
            _try_build(sim, build_type, catalog, mechanics, events, t, placement)
    if "expand_when" in params and params.get("expand_when"):
        player0 = sim.players.get(0)
        race = player0.race if player0 is not None else "terran"
        base_refs = _base_type_refs(catalog)
        bases = [b for b in sim.buildings if b.owner == 0 and b.type_ref in base_refs]
        base_type = _base_type_for_race(catalog, race)
        if len(bases) < 2 and base_type is not None:
            _try_build(sim, base_type, catalog, mechanics, events, t, None, allow_missing_placement=True)


def _already_building(sim: _SimState, build_type: str, placement: Any) -> bool:
    """True when this policy's building already exists (or is going up) at its placement.

    One placement holds one building, so a build_when policy that fires every tick was ordering
    the same structure over and over.  Nobody noticed while it only wasted minerals; with the
    zerg drone-morph rule it also ate a worker per tick.
    """
    target = getattr(placement, "tl", None)
    for building in sim.buildings:
        if building.owner != 0 or building.type_ref != build_type:
            continue
        if target is None:
            return True
        if building.placement is not None and building.placement.tl == target:
            return True
    return False


def _is_worker(catalog: GameCatalog, type_ref: str) -> bool:
    try:
        entry = catalog.resolve(type_ref)
    except KeyError:
        return False
    return "worker" in entry.roles


def _try_train(
    sim: _SimState,
    unit_ref: str,
    catalog: GameCatalog,
    mechanics: RaceMechanics,
    events: list[ProjectionEvent],
    t: float,
) -> bool:
    """Queue one training order if mechanics says the game would accept it now.

    Cost, supply and requirements are mechanics' answer (can_train), not a local copy of part of
    it: the local copy checked only minerals and vespene, so the projection trained straight past
    the supply cap and predicted production SC2 would have refused.
    """
    try:
        unit_type = catalog.resolve(unit_ref)
    except KeyError:
        return False
    producer = next(
        (
            b
            for b in sim.buildings
            if b.owner == 0
            and b.type_ref in unit_type.produced_by
            and (b.progress is None or b.progress >= 1.0)
            and not b.production.get("queue")
        ),
        None,
    )
    if producer is None:
        return False
    frame = sim.to_game_state()
    ok, _problems = mechanics.can_train(frame, catalog, unit_ref, producer)
    if not ok:
        return False
    if mechanics.train_blockers(frame, catalog, unit_type, sim.race_resources):
        return False
    mechanics.consume_for_train(unit_type, sim.race_resources)
    # Supply cost prices the ORDER (a zergling order is a pair), not each spawned entity;
    # SC2 charges it when the order starts, so the projection must too (ADR-0036 section 3).
    _update_player(
        sim,
        minerals=-int(unit_type.costs.get("minerals", 0)),
        vespene=-int(unit_type.costs.get("vespene", 0)),
        supply_used=int(unit_type.supply_cost or 0),
    )
    queue = list(producer.production.get("queue", ()))
    queue.append(unit_ref)
    _replace_building(sim, _with_queue(producer, queue))
    events.append(ProjectionEvent(time=t, kind="train_started", payload={"type_ref": unit_ref}))
    return True


def _try_build(
    sim: _SimState,
    build_type: str,
    catalog: GameCatalog,
    mechanics: RaceMechanics,
    events: list[ProjectionEvent],
    t: float,
    placement: Placement | None,
    allow_missing_placement: bool = False,
) -> bool:
    try:
        entry = catalog.resolve(build_type)
    except KeyError:
        return False
    size = entry.footprint_size or 1
    if placement is not None and placement.resolved and placement.tl is not None:
        resolved = placement
        approximate = False
    elif placement is None and not allow_missing_placement:
        return False
    else:
        resolved = Placement.explicit(tl=GridPos(0, 0), size=size)
        approximate = True
    ok, _problems = mechanics.can_build(sim.to_game_state(), catalog, build_type, resolved)
    if not ok:
        return False
    # Cost is paid now; the supply it provides only counts when it finishes (see the progress
    # loop in simulate) - otherwise the projection thinks an ordered depot already helps.
    _update_player(
        sim,
        minerals=-int(entry.costs.get("minerals", 0)),
        vespene=-int(entry.costs.get("vespene", 0)),
    )
    if mechanics.build_consumes_worker():
        # Zerg buildings are morphed drones: the worker is gone the moment the build starts.
        for i, unit in enumerate(sim.units):
            if unit.owner == 0 and _is_worker(catalog, unit.type_ref):
                del sim.units[i]
                break
    sim.buildings.append(
        BuildingInstance(
            building_ref=f"{build_type}-{sim.seq}-{len(sim.buildings)}",
            type_ref=build_type,
            owner=0,
            placement=resolved,
            hp=100.0,
            hp_max=100.0,
            progress=0.0,
        )
    )
    # Carry the placement only when it is real: a fabricated (0,0) would make the cockpit
    # draw a building in the map corner that the plan never actually places.
    tl = resolved.tl
    events.append(
        ProjectionEvent(
            time=t,
            kind="build_started",
            payload={
                "type_ref": build_type,
                "placement": None
                if approximate or tl is None
                else {"x": int(tl.x), "y": int(tl.y), "size": int(resolved.size or size)},
            },
        )
    )
    return True
