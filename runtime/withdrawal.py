"""Form the next wave near the ramp without leasing or counting distant recruits."""

from math import ceil
from typing import Any

from game import GameState, Point2, UnitInstance
from game.events import Intent

from .strategy_state import StrategyRuntimeState

INFANTRY = ("terran/marine", "terran/marauder")


def stage_reserves(
    s: StrategyRuntimeState,
    world: GameState,
    home: Point2,
    free: dict[str, UnitInstance],
    claimed: set[str],
    orders: list[Intent],
) -> None:
    battle = s.variables.get("_battle", {})
    d = battle.get("decision", {})
    now = world.game_time
    old = s.variables.pop("_assembly", {})
    if (
        s.active_step_id != "retreat"
        or d.get("time") != now
        or not d.get("ramp")
        or battle.get("goal_kind") == "defend"
        or d.get("early_defense")
    ):
        return
    rally = Point2(*d["ramp"])
    if rally.distance(home) > 30 or any(u.owner > 0 and u.hp > 0 and u.pos.distance(rally) <= 24 for u in world.units):
        return
    prior = old.get("sent", {})
    retry = s.variables.get("_reinforcement_retry", {})
    reserves = [
        u
        for ref, u in free.items()
        if ref not in claimed
        and u.type_ref in INFANTRY
        and u.hp_ratio >= 0.55
        and u.progress >= 1
        and now >= retry.get(ref, -1)
        and u.pos.distance(rally) <= 38
        and (not u.orders or ref in prior)
    ]
    reserves = sorted(reserves, key=lambda u: (u.pos.distance(rally), u.unit_ref))[:44]
    # Already stationed units are useful even without a move order. Do not
    # keep sending orders to stationary defenders just to clear the idle flag.
    nearby = [u.unit_ref for u in reserves if u.pos.distance(rally) <= 10]
    sent = {u.unit_ref: prior[u.unit_ref] for u in reserves if u.unit_ref in prior}
    for kind in INFANTRY:
        refs = tuple(
            u.unit_ref
            for u in reserves
            if u.type_ref == kind
            and not u.orders
            and u.pos.distance(rally) > 6
            and now - sent.get(u.unit_ref, -100) >= 9
        )
        if refs:
            orders.append(Intent(kind="attack", type_ref=kind, unit_refs=refs, target=rally, reason="reinforce_stage"))
            sent.update({ref: now for ref in refs})
    claimed.update(u.unit_ref for u in reserves)
    s.variables["_assembly"] = dict(
        at=now,
        near=nearby,
        sent=sent,
        formed_at=old.get("formed_at", now) if len(nearby) >= 8 and len(old.get("near", ())) >= 8 else now,
    )


def ready_to_regroup(
    s: StrategyRuntimeState, world: GameState, rally: Point2, front: list[UnitInstance], required: int, unsafe: bool
) -> bool:
    """Only enter regroup early. Departure still requires a fresh, physical headcount."""
    a: dict[str, Any] = s.variables.get("_assembly", {})
    now = world.game_time
    if (
        unsafe
        or not front
        or s.active_step_id != "retreat"
        or not a
        or not 0 <= now - a["at"] <= 1.5
        or now - a["formed_at"] < 3
    ):
        return False
    refs = set(a["near"])
    ready = sum(
        u.owner == 0 and u.unit_ref in refs and u.hp_ratio >= 0.55 and u.pos.distance(rally) <= 10 for u in world.units
    )
    approaching = sum(u.pos.distance(rally) <= 22 for u in front)
    # A full replacement may prepare while the rearguard is still walking.
    return ready >= 8 and (
        ready >= max(12, required, ceil(len(front) * 2.5))
        or (approaching >= ceil(len(front) * 0.6) and ready + approaching >= required)
    )
