"""Bounded forward infantry cohorts, kept out of front strength until arrival.

Only free units are commanded. A player or another group can take any member;
the following tick drops that member without reclaiming it. This is strategy-local
rendezvous bookkeeping, not a global command or ownership ledger.
"""

from typing import Any

from game import GameCatalog, GameState, Point2
from game.events import Intent
from game.state import UnitInstance

from .battle_strength import effective_power, main_body
from .event_source import EventSnapshot
from .executor import FlowRuntimeExecutor
from .group_manager import GroupManager
from .strategy_state import StrategyRuntimeState
from .withdrawal import stage_reserves

INFANTRY = frozenset({"terran/marine", "terran/marauder"})


def _center(units: list[UnitInstance]) -> Point2:
    return Point2(sum(u.pos.x for u in units) / len(units), sum(u.pos.y for u in units) / len(units))


def _damaged(units: list[UnitInstance], events: EventSnapshot | None) -> bool:
    return events is not None and any("took_damage" in events.unit_events.get(u.unit_ref, ()) for u in units)


def _route_outmatched(units: list[UnitInstance], world: GameState, catalog: GameCatalog) -> bool:
    center = _center(units)
    enemy = sum(
        effective_power(u, catalog) for u in world.units if u.owner not in (0, -1) and u.pos.distance(center) <= 19
    )
    enemy += sum(
        effective_power(b, catalog)
        for b in world.buildings
        if b.owner not in (0, -1) and b.placement.center is not None and b.placement.center.distance(center) <= 19
    )
    return enemy > sum(effective_power(u, catalog) for u in units) * 1.2


def ready_batch(
    state: StrategyRuntimeState,
    groups: GroupManager,
    gid: str,
    front: list[UnitInstance],
    own: dict[str, UnitInstance],
    claimed: set[str],
    now: float,
    minimum: int,
    *,
    follow: bool = False,
) -> list[UnitInstance]:
    """Apply the same reservation, cooldown and group limits before scouting and dispatch."""
    if not follow and state.variables.get("_reinforcement_batch"):
        return []
    if now - state.variables.get("_reinforcement_sent_at", -1000) < (18 if follow else 24 if minimum else 45):
        return []
    retry = state.variables.get("_reinforcement_retry", {})
    candidates = sorted(
        (
            u
            for u in groups.pool.free_units()
            if u.unit_ref in own
            and u.unit_ref not in claimed
            and u.type_ref in INFANTRY
            and now >= retry.get(u.unit_ref, -1)
        ),
        key=lambda u: u.unit_ref,
    )
    selected: list[UnitInstance] = []
    for type_ref in sorted(INFANTRY):
        spec = groups.get(gid).composition.get(type_ref, {})
        target_count = spec.get("target") or spec.get("min") or 0
        maximum = spec.get("max")
        cap = min(target_count, maximum if maximum is not None else target_count)
        room = max(0, cap - sum(u.type_ref == type_ref for u in front))
        selected.extend([u for u in candidates if u.type_ref == type_ref][:room])
    # A full second economy can produce more than 16 recruits during a crossing.
    limit = 32 if minimum and len(selected) >= 32 else 16
    members = sorted(selected, key=lambda u: u.unit_ref)[:limit]
    return members if len(members) >= (minimum or 8) else []


def _join_waiting(
    state: StrategyRuntimeState,
    groups: GroupManager,
    gid: str,
    front: list[UnitInstance],
    own: dict[str, UnitInstance],
    claimed: set[str],
    now: float,
) -> None:
    """Absorb idle recruits already at the main body even while a distant batch is marching."""
    if len(groups.pool.free) < 8 or len(front) < 4:
        return
    center = main_body(front) or _center(front)
    retry = state.variables.get("_reinforcement_retry", {})
    waiting = [
        own[ref]
        for ref in groups.pool.free
        if ref in own
        and ref not in claimed
        and own[ref].type_ref in INFANTRY
        and not own[ref].orders
        and now >= retry.get(ref, -1)
        and own[ref].pos.distance(center) <= 11
    ]
    if len(waiting) < 4:
        return
    joined = groups.refill_from_pool(gid, anchor=center, free_units=waiting)
    if joined:
        state.variables["_arrivals"] = state.variables.get("_arrivals", 0) + len(joined)
        wave = state.variables["_battle"].setdefault("wave", [])
        wave.extend(u.unit_ref for u in joined if u.unit_ref not in wave)
        front.extend(joined)


def columns(state: StrategyRuntimeState) -> list[dict[str, Any]]:
    return [state.variables[k] for k in ("_reinforcement_batch", "_following") if state.variables.get(k)]


def _advance(
    batch: dict[str, Any],
    state: StrategyRuntimeState,
    groups: GroupManager,
    catalog: GameCatalog,
    gid: str,
    front: list[UnitInstance],
    own: dict[str, UnitInstance],
    home: Point2,
    world: GameState,
    events: EventSnapshot | None,
    safe: bool,
    intents: list[Intent],
) -> bool:
    now = world.game_time
    decision = state.variables.get("_battle", {}).get("decision", {})
    members = [own[r] for r in batch["refs"] if r in own and r in groups.pool.free]
    batch["refs"] = [u.unit_ref for u in members]
    if not members:
        return False
    target = Point2(*batch["target"])
    if batch["mode"] == "front" and (
        not safe
        or _damaged(members, events)
        or _route_outmatched(members, world, catalog)
        or now - batch["started"] >= 90
    ):
        target = Point2(*state.variables.get("_field", {}).get("return_point", home))
        batch.update(mode="home", target=list(target), last_sent=None, recalled_at=now)
    if batch["mode"] == "home" and batch["last_sent"] is not None:
        members = [u for u in members if u.pos.distance(home) > 10 and u.pos.distance(target) > 5]
        if members and now - batch.setdefault("recalled_at", now) >= 75:
            # Let their current return orders stand, but unblock the next cohort.
            retry = state.variables.get("_reinforcement_retry", {})
            state.variables["_reinforcement_retry"] = {
                **{r: until for r, until in retry.items() if r in own and until > now},
                **{u.unit_ref: now + 45 for u in members},
            }
            return False
    elif batch["mode"] == "front":
        center = main_body(front) or _center(front)
        nearby = [u for u in members if u.pos.distance(center) <= 12]
        joined = groups.refill_from_pool(gid, anchor=center, free_units=nearby)
        if joined:
            state.variables["_arrivals"] = state.variables.get("_arrivals", 0) + len(joined)
            front.extend(joined)
            wave = state.variables["_battle"].setdefault("wave", [])
            wave.extend(u.unit_ref for u in joined if u.unit_ref not in wave)
        members = [u for u in members if u.unit_ref in groups.pool.free]
        # Once the main body has advanced, an old waypoint can strand the last
        # few recruits. Use only current allies, keeping the existing recall checks.
        if (
            members
            and decision.get("field")
            and center.distance(target) > 18
            and now - batch.get("shifted", batch["started"]) >= 12
        ):
            target = center
            batch.update(target=list(center), last_sent=None, shifted=now)
        # A fixed rendezvous point is refreshed only after the cohort reaches it.
        if members and _center(members).distance(target) <= 10 and center.distance(target) > 12:
            target = center
            batch.update(target=[target.x, target.y], last_sent=None)
    batch["refs"] = [u.unit_ref for u in members]
    if not members:
        return False
    if batch["last_sent"] is not None and now - batch["last_sent"] < 5:
        return True
    batch["last_sent"] = now
    for type_ref in sorted(INFANTRY):
        refs = tuple(u.unit_ref for u in members if u.type_ref == type_ref)
        if refs:
            intents.append(
                Intent(
                    kind="attack" if batch["mode"] == "front" else "move",
                    type_ref=type_ref,
                    unit_refs=refs,
                    target=target,
                    reason="reinforce_forward" if batch["mode"] == "front" else "reinforce_recall",
                )
            )
    return True


def _guard(
    state: StrategyRuntimeState,
    world: GameState,
    home: Point2,
    groups: GroupManager,
    own: dict[str, UnitInstance],
    claimed: set[str],
    intents: list[Intent],
) -> None:
    """Order idle reserves to cover the attacked base while the main force returns."""
    now = world.game_time
    if now - state.variables.get("_guard_at", -100) < 4:
        return
    target = Point2(*state.variables["_battle"]["goal"])
    if target != home and not any(
        b.owner == 0
        and b.type_ref in {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}
        and b.placement.center == target
        for b in world.buildings
    ):
        return
    if not any(
        u.owner > 0 and u.hp > 0 and u.pos.distance(target) <= 24 and (u.combat is None or u.combat.ground_dps > 0)
        for u in world.units
    ):
        return
    reserve = sorted(
        (
            u
            for r, u in own.items()
            if r in groups.pool.free
            and r not in claimed
            and u.type_ref in INFANTRY
            and not u.orders
            and u.hp > 0
            and u.pos.distance(target) <= 32
        ),
        key=lambda u: (u.pos.distance(target), u.unit_ref),
    )[:24]
    if not reserve:
        return
    state.variables["_guard_at"] = now
    state.variables["_guard_orders"] = state.variables.get("_guard_orders", 0) + len(reserve)
    for kind in sorted(INFANTRY):
        refs = tuple(u.unit_ref for u in reserve if u.type_ref == kind)
        if refs:
            intents.append(
                Intent(kind="attack", type_ref=kind, unit_refs=refs, target=target, reason="reinforce_guard")
            )
            claimed.update(refs)


def reinforcement_intents(
    executor: FlowRuntimeExecutor,
    world: GameState,
    home: Point2 | None,
    events: EventSnapshot | None = None,
) -> list[Intent]:
    groups, catalog = executor.groups, executor.catalog
    if catalog is None:
        return []
    states = list(executor.strategies.values())
    intents: list[Intent] = []
    # Several instances must not dispatch the same still-free marching cohort.
    claimed = {ref for s in states for c in columns(s) for ref in c.get("refs", ())}
    claimed.update(ref for s in states for ref in s.variables.get("_field", {}).get("scouts", {}))
    own = {u.unit_ref: u for u in world.units if u.owner == 0}
    now = world.game_time
    for state in states:
        active = (
            state.status == "RUNNING"
            and state.ir.source.get("strategy_id") == "sustain_push"
            and state.ir.params.get("adaptive", True)
        )
        if not active:
            stopped_refs = [r for c in columns(state) for r in c["refs"]]
            stopped_refs.extend(state.variables.pop("_assembly", {}).get("sent", {}))
            state.variables.pop("_reinforcement_batch", None)
            state.variables.pop("_following", None)
            for type_ref in sorted(INFANTRY):
                refs = tuple(
                    r for r in stopped_refs if r in groups.pool.free and r in own and own[r].type_ref == type_ref
                )
                if refs:
                    intents.append(Intent(kind="stop", type_ref=type_ref, unit_refs=refs, reason="reinforce_cancel"))
            continue
        gid = next((s.get("bound_group_id") for s in state.ir.group_slots if s["name"] == "main"), None)
        if home is None or gid not in groups.groups or groups.get(gid).status != "active":
            continue
        front = [own[u.unit_ref] for u in groups.pool.group_units(gid) if u.unit_ref in own]
        decision = state.variables.get("_battle", {}).get("decision", {})
        battle = state.variables.get("_battle", {})
        defense = battle.get("goal_kind") == "defend"
        withdrawing = (decision.get("command") or {}).get("mode") == "withdraw"
        if (
            defense
            and not withdrawing
            and battle.get("goal")
            and decision.get("time") == now
            and state.active_step_id in {"attack", "retreat"}
        ):
            _guard(state, world, home, groups, own, claimed, intents)
        if state.active_step_id == "retreat" or "_assembly" in state.variables:
            stage_reserves(
                state, world, home, {r: u for r, u in own.items() if r in groups.pool.free}, claimed, intents
            )
        if (
            not defense
            and not withdrawing
            and state.active_step_id == "attack"
            and decision.get("time") == now
            and decision.get("field")
        ):
            _join_waiting(state, groups, gid, front, own, claimed, now)
        safe = (
            not defense
            and not withdrawing
            and state.active_step_id == "attack"
            and decision.get("time") == now
            and decision.get("reason") not in {"local_force_disadvantage", "defend_home"}
            and len(front) > 3
            and sum(u.hp_ratio for u in front) / len(front) >= 0.5
        )
        moving = columns(state)
        if safe:
            minimum = decision.get("field", {}).get("reinforce_min", 0)
            follow = bool(moving)
            if len(moving) < 2 and (minimum or (not follow and decision.get("reason") == "reinforce_forward")):
                # The other column's orders and timer stay independent. Count its
                # eventual members against capacity, never against current power.
                reserved = [
                    own[r]
                    for c in moving
                    if c["mode"] == "front"
                    for r in c["refs"]
                    if r in own and r in groups.pool.free
                ]
                members = ready_batch(
                    state,
                    groups,
                    gid,
                    front + reserved,
                    own,
                    claimed,
                    now,
                    max(10, minimum) if follow else minimum,
                    follow=follow,
                )
                if members:
                    target = main_body(front) or _center(front)
                    moving.append(
                        dict(
                            refs=[u.unit_ref for u in members],
                            target=list(target),
                            started=now,
                            last_sent=None,
                            mode="front",
                        )
                    )
                    state.variables["_reinforcement_sent_at"] = now
                    claimed.update(u.unit_ref for u in members)
                    if follow:
                        state.variables["_followers_sent"] = state.variables.get("_followers_sent", 0) + 1
        live = [
            c
            for c in moving
            if _advance(c, state, groups, catalog, gid, front, own, home, world, events, safe, intents)
        ]
        for key in ("_reinforcement_batch", "_following"):
            state.variables.pop(key, None)
        if live:
            state.variables["_reinforcement_batch"] = live[0]
        if len(live) > 1:
            state.variables["_following"] = live[1]
    return intents
