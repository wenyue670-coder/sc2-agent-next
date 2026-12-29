"""Bounded firing groups and short reload moves on the existing infantry lease."""

from dataclasses import replace
from math import hypot
from typing import Any

from game import GameState, Point2, UnitInstance
from game.events import Intent
from planning.contingency import branch

from . import line_defense
from .deployment import cell as _cell
from .deployment import deploy
from .engagement import INFANTRY, life, opponents, weapon
from .flank import turn
from .march_orders import finalize
from .support import escort
from .threats import BLAST
from .threats import kind as threat_kind

Command = tuple[str, Point2 | str]


def position(
    unit: UnitInstance,
    nearest: UnitInstance,
    allies: list[UnitInstance],
    enemies: list[UnitInstance],
    geometry: dict[str, Any],
    world: GameState,
    distance: float,
) -> Point2 | None:
    path = geometry.get("pathing")
    step = geometry.get("pathing_step")
    if not path or not isinstance(step, int) or step < 1:
        return None
    origin = unit.pos
    dx, dy = origin.x - nearest.pos.x, origin.y - nearest.pos.y
    norm = hypot(dx, dy)
    if norm < 0.15:
        return None
    heights = geometry.get("height")
    old = _cell(heights, origin, step)
    choices = []
    for a, b in ((1.0, 0.0), (0.8, 0.6), (0.8, -0.6), (0.45, 0.89), (0.45, -0.89)):
        x = (a * dx - b * dy) * distance / norm
        y = (b * dx + a * dy) * distance / norm
        p = Point2(origin.x + x, origin.y + y)
        if any(_cell(path, Point2(origin.x + t * x, origin.y + t * y), step) != 1 for t in (0.35, 0.7, 1.0)):
            continue
        if any(c.placement.center and c.placement.center.distance(p) < 2 for c in world.buildings):
            continue
        high = _cell(heights, p, step)
        if old is not None and high is not None and abs(high - old) > 10:
            continue
        gap = min(p.distance(e.pos) for e in enemies)
        if gap < norm + 0.25:
            continue
        support = sum(u.pos.distance(p) < 5 for u in allies if u.unit_ref != unit.unit_ref)
        if not support:
            continue
        crowd = sum(u.pos.distance(p) < 0.85 for u in allies if u.unit_ref != unit.unit_ref)
        options = sum(
            _cell(path, Point2(p.x + i * step, p.y + j * step), step) == 1
            for i, j in ((1, 0), (0, 1), (-1, 0), (0, -1))
        )
        score = gap + 0.16 * min(6, support) + 0.25 * options - 0.7 * crowd
        choices.append((score, p))
    return max(choices, key=lambda v: v[0])[1] if choices else None


def assignments(
    mode: str,
    allies: list[UnitInstance],
    enemies: list[UnitInstance],
    geometry: dict[str, Any],
    world: GameState,
    risk: bool,
    defense: bool,
    recent: dict[str, float],
    screened: dict[str, float] | None = None,
) -> dict[str, Command]:
    orders: dict[str, Command] = {}
    damage: dict[str, float] = {}
    movers = 0
    # Keep a firing line. A base under attack never withdraws its entire screen.
    cap = max(1, len(allies) // (5 if defense else 3))
    exposed = sorted(allies, key=lambda u: (u.hp_ratio, u.unit_ref))
    for u in exposed:
        c = u.combat
        if not c or c.cooldown_loops is None or recent.get(u.unit_ref, -5) > world.game_time - 0.58:
            continue
        e = min(enemies, key=lambda enemy: u.pos.distance(enemy.pos))
        gap = u.pos.distance(e.pos)
        melee = bool(e.combat and e.combat.ground_range <= 1.5)
        kite = gap <= 4.6 and (melee or risk or u.hp_ratio < 0.55)
        if mode == "K":
            kite = gap <= 5.6 and (melee or risk or u.hp_ratio < 0.85 or not defense)
        if mode == "F":
            kite = gap <= 3.2 and (melee or u.hp_ratio < 0.35)
        if mode == "L":
            kite = gap <= 5.2 and (risk or u.hp_ratio < 0.7 or melee)
        # Slow the exposed leading edge on the approach, before enemy fire.
        # An attack-move to supported ground still allows firing on contact.
        if (
            not defense
            and movers < cap
            and mode == "L"
            and (screened or {}).get(u.unit_ref, -5) <= world.game_time - 3
            and 6.5 < gap < 10
            and (risk or sum(a.pos.distance(e.pos) > gap + 2 for a in allies) > len(allies) * 0.45)
        ):
            p = position(u, e, allies, enemies, geometry, world, 2.6)
            if p:
                orders[u.unit_ref] = ("screen", p)
                movers += 1
                continue
        if movers < cap and c.cooldown_loops >= 4 and kite:
            step = min(2.4 if mode == "K" else 1.7, 0.65 + c.cooldown_loops * 0.13)
            p = position(u, e, allies, enemies, geometry, world, step)
            if p:
                orders[u.unit_ref] = ("move", p)
                movers += 1
                continue
        if c.cooldown_loops > 1.5:
            continue
        targets = []
        for target in enemies:
            dps, reach = weapon(u, target)
            distance = u.pos.distance(target.pos)
            if not dps or distance > reach + 0.5 or not target.combat:
                continue
            hp = life(target) - damage.get(target.unit_ref, 0)
            if hp <= 0:
                continue
            close = target.combat.ground_range <= 1.5 and distance < 3.5
            threat = min(40.0, target.combat.ground_dps)
            burst = threat_kind(target) in BLAST
            score = threat * 0.55 + 75 / (1 + hp / 32) - distance + 12 * close + 30 * burst
            if mode == "F":
                score += threat + 18 * burst + 12 * (hp < 25)
            elif mode == "K":
                score += 24 * close - 2 * distance
            elif mode == "L":
                score += 12 * (hp < 45) - 3 * distance
            if target.type_ref == "zerg/baneling" and distance <= 5.5:
                score += 110
            targets.append((score, target))
        if not targets:
            continue
        best = max(targets, key=lambda t: (t[0], t[1].unit_ref))[1]
        # Reserve only one projected volley, never a kill or a persistent target.
        damage[best.unit_ref] = damage.get(best.unit_ref, 0) + (10 if u.type_ref.endswith("marauder") else 6)
        if not u.orders or str(u.orders[0].get("target_tag")) != best.unit_ref:
            orders[u.unit_ref] = ("focus_fire", best.unit_ref)
    return orders


def coordinate(p: Any, world: GameState, intents: list[Intent]) -> list[Intent]:
    s = p.executor.strategies.get(p.config.strategy_instance_id)
    if (
        not s
        or s.status != "RUNNING"
        or s.ir.source.get("strategy_id") != "sustain_push"
        or not s.ir.params.get("adaptive", True)
    ):
        return intents
    line_defense.prepare(p, world, s, intents)
    output = line_defense.orders(s, world, manage(p, world, s, intents))
    return finalize(p, world, s, output)


def manage(p: Any, world: GameState, s: Any, intents: list[Intent]) -> list[Intent]:
    intents = intents + escort(p, world, s, intents)
    memory = s.variables.get("_battle", {})
    d = memory.get("decision", {})
    if d.get("time") != world.game_time:
        return intents
    if (d.get("command") or {}).get("mode") == "withdraw":
        return intents
    defense = memory.get("goal_kind") == "defend"
    if not defense and (s.active_step_id != "attack" or d.get("reason") == "local_force_disadvantage"):
        return intents
    if d.get("focus_ref") or d.get("endgame") and not d.get("exchange"):
        return intents
    gid = next((slot.get("bound_group_id") for slot in s.ir.group_slots if slot["name"] == "main"), None)
    if gid not in p.groups.groups or p.groups.get(gid).status != "active":
        return intents
    excluded = {
        r for i in intents if i.reason != "flow" or i.kind not in {"attack", "hold_position"} for r in i.unit_refs
    }
    excluded.update(p.pool.user_leased)
    excluded.update(s.variables.get("_field", {}).get("diverted", ()))
    excluded.update(memory.get("reserve_refs", ()))
    refs = {u.unit_ref for u in p.pool.group_units(gid)} - excluded
    front = [u for u in world.units if u.owner == 0 and u.unit_ref in refs and u.type_ref in INFANTRY and u.hp > 0]
    if len(front) < 3:
        return intents
    state = s.variables.setdefault("_micro", {})
    now = world.game_time
    recent = {r: t for r, t in state.get("recent", {}).items() if r in refs and 0 <= now - t < 1}
    state["recent"] = recent
    screened = {r: t for r, t in state.get("screened", {}).items() if r in refs and 0 <= now - t < 3}
    state["screened"] = screened
    exchange = d.get("exchange") or {}
    orders: dict[str, Command] = {}
    different: set[str] = set()
    plan = s.variables.get("_contingency") or {}
    if plan and not plan["since"] <= now < plan["until"]:
        plan = {}
    # React only to a visible armed group. Rapid small skirmishes need no redeployment.
    if exchange and (exchange["foes"] >= 2 or exchange.get("explosive")) and now >= state.get("next", 0):
        state["next"] = now + 0.32
        center = Point2(sum(u.pos.x for u in front) / len(front), sum(u.pos.y for u in front) / len(front))
        enemies = opponents(world, center)
        if enemies:
            risk = exchange["outlook"] == "risk"
            local = plan.get("local") or ("K" if exchange["melee"] * 2 >= exchange["foes"] else "L" if risk else "F")
            mode = "L" if s.variables.get("_arsenal", {}).get("fixed") else plan.get("mode", local)
            policy = s.variables.get("_arsenal", {})
            if policy.get("role"):
                local = policy["local_mode"]
                mode = policy["selected"]
            geometry = getattr(p.port, "map_geometry", None) or {}
            args = (front, enemies, geometry, world, risk, defense, recent, screened)
            applied = branch(mode, exchange)
            alternative = branch(local, exchange)
            orders = assignments(applied, *args)
            if applied != alternative:
                shadow = assignments(alternative, *args)
                different = {r for r in orders if orders[r] != shadow.get(r)}
            d["micro"] = dict(
                mode=mode,
                applied=applied,
                alternative=alternative,
                local=local,
                plan=plan.get("id"),
                different=len(different),
                focus=sum(k == "focus_fire" for k, _ in orders.values()),
                moves=sum(k == "move" for k, _ in orders.values()),
                screens=sum(k == "screen" for k, _ in orders.values()),
            )
    protected: set[str] = set()
    arsenal = s.variables.get("_arsenal", {})
    if (
        arsenal
        and s.active_step_id != "retreat"
        and arsenal.get("revision") == p.control.revision
        and 0 <= now - arsenal.get("now", -10) < 1
        and p.config.macro_enabled
    ):
        # A short evasive move must not be cancelled by the next attack-move refresh.
        locks = state.get("escapes", {})
        current = set()
        for u in front:
            until = locks.get(u.unit_ref, 0)
            if now < until and u.orders and "MOVE" in str(u.orders[0].get("ability", "")).upper():
                current.add(u.unit_ref)
        state["escapes"] = {ref: locks[ref] for ref in current}
        adjustments = deploy(
            world,
            front,
            arsenal,
            getattr(p.port, "map_geometry", None) or {},
            state.setdefault("deployment", {}),
            defense,
            Point2(*d["target"]) if d.get("target") else None,
        )
        for ref in current:
            if ref not in adjustments or adjustments[ref][0] != "dodge":
                orders.pop(ref, None)
                adjustments.pop(ref, None)
                protected.add(ref)
        for ref, (action, _) in adjustments.items():
            if action in {"dodge", "bypass"}:
                state["escapes"][ref] = now + 1.1
        if d.get("turn") and d.get("leg") and not defense:
            turn(world, front, Point2(*d["leg"]), adjustments, protected, state)
            for ref in protected:
                orders.pop(ref, None)
        elif d.get("pull") and d.get("leg") and not defense:
            step = Point2(*d["leg"])
            for u in front:
                ref = u.unit_ref
                if (
                    ref not in protected
                    and ref not in adjustments
                    and u.pos.distance(step) > 3
                    and now - recent.get(ref, -10) >= 0.7
                ):
                    adjustments[ref] = ("disengage", step)
        orders.update(adjustments)
        different.difference_update(adjustments)
    # Idle shooters must resume their destination when a short move completes or a target dies.
    prior = state.get("last", {})
    resume = d.get("target")
    for u in front:
        ref = u.unit_ref
        if (
            resume
            and not u.orders
            and ref not in orders
            and ref not in protected
            and ref in prior
            and 0.6 <= now - prior[ref] <= 6
            and (defense and d.get("intercept") or not defense)
        ):
            orders[ref] = ("attack", Point2(*resume))
    state["last"] = {r: t for r, t in prior.items() if r in refs and 0 <= now - t <= 6}
    if not orders and not protected:
        return intents
    output = []
    for intent in intents:
        keep = tuple(r for r in intent.unit_refs if r not in orders and r not in protected)
        if keep or not intent.unit_refs:
            output.append(intent if keep == intent.unit_refs else replace(intent, unit_refs=keep))
    batches: dict[tuple[str, Command, bool], list[str]] = {}
    for u in front:
        r = u.unit_ref
        if r not in orders:
            continue
        command = orders[r]
        recent[r] = now
        if command[0] == "screen":
            screened[r] = now
        if command[0] == "attack":
            state["last"].pop(r, None)
        else:
            state["last"][r] = now
        batches.setdefault((u.type_ref, command, r in different), []).append(r)
    for (kind, (action, target), changed), group in batches.items():
        output.append(
            Intent(
                kind="attack"
                if action in {"screen", "stage"}
                else "move"
                if action in {"dodge", "spread", "bypass", "disengage", "flank"}
                else action,
                target=target,
                unit_refs=tuple(group),
                type_ref=kind,
                reason="contact_" + action,
                params={"require_enemy": action == "focus_fire", "plan_delta": changed},
            )
        )
    return output
