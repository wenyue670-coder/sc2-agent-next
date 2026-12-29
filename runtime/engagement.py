"""Six-second contact estimate. Only current weapon observations enter the exchange."""

from typing import Any

from game import GameState, Point2, UnitInstance

from .threats import BLAST, PROJECTILES, SIEGED, TANK, kind, ranged, visible

HORIZON = 6.0
INFANTRY = {"terran/marine", "terran/marauder"}
# Keep the raw SDK alias distinct. Only detected units enter the visible opponent set.
SPECIAL = {"zerg/infestor", "zerg/lurker", "unknown/lurkermpburrowed", "zerg/viper", "zerg/ravager"}


def dangerous(u: UnitInstance) -> bool:
    # Self-destruct and spell units may have no ordinary weapon in the SDK.
    return bool(
        u.combat
        and kind(u) not in PROJECTILES
        and (u.combat.ground_dps > 0 or kind(u) in BLAST or u.type_ref in SPECIAL)
    )


def intruder(world: GameState, goal: Point2, center: Point2, count: int) -> Point2 | None:
    points = [
        u.pos
        for u in world.units
        if u.owner not in (0, -1)
        and dangerous(u)
        and u.pos.distance(goal) <= 24
        and (count >= 3 or u.pos.distance(center) <= 8)
    ]
    return min(points, key=center.distance) if count and points else None


def opponents(world: GameState, center: Point2) -> list[UnitInstance]:
    result = []
    for u in world.units:
        if u.owner in (0, -1) or u.hp <= 0 or not dangerous(u) or u.pos.distance(center) > 20:
            continue
        if not visible(world, u.pos):
            continue
        result.append(u)
    return result


def weapon(u: UnitInstance, target: UnitInstance) -> tuple[float, float]:
    c = u.combat
    if not c:
        return 0, 0
    if target.combat and target.combat.flying:
        return c.air_dps, c.air_range
    return c.ground_dps, c.ground_range


def life(u: UnitInstance) -> float:
    return float(u.hp + (u.combat.shields if u.combat else 0))


def pressure(group: list[UnitInstance], foes: list[UnitInstance]) -> tuple[float, int]:
    total = 0.0
    ready = 0
    for unit in group:
        if not unit.combat:
            continue
        if unit.type_ref == "zerg/baneling":
            # One possible detonation, with crowding around its nearest target.
            # This is a damage allowance, not six seconds of sustained DPS.
            nearest = min(foes, key=lambda t: t.pos.distance(unit.pos))
            dist = nearest.pos.distance(unit.pos)
            crowded = sum(t.pos.distance(nearest.pos) <= 2.2 for t in foes)
            total += min(3, crowded) * min(30, life(nearest)) * max(0, 1 - dist / 16)
            ready += int(dist <= 3)
            continue
        attack = 0.0
        immediate = False
        for foe in foes:
            dps, reach = weapon(unit, foe)
            if not dps:
                continue
            gap = max(0.0, unit.pos.distance(foe.pos) - reach - 0.5)
            # Distance and reload overlap. A closing speed of 3 tiles/s is an estimate.
            wait = max((unit.combat.cooldown_loops or 0) / 22.4, gap / 3)
            attack = max(attack, dps * (HORIZON - wait))
            immediate |= gap == 0
        if attack and kind(unit) in BLAST:
            # Only amplify an observed weapon volley when nearby bodies can share the hit.
            nearest = min(foes, key=lambda t: t.pos.distance(unit.pos))
            adjacent = sum(t.pos.distance(nearest.pos) < 1.75 for t in foes if t is not nearest)
            attack *= 1 + min(0.8, 0.2 * adjacent)
        total += attack
        ready += int(immediate)
    return total, ready


def estimate(front: list[UnitInstance], foes: list[UnitInstance]) -> dict[str, Any] | None:
    if not foes or not front:
        return None
    friends = [u for u in front if u.combat and u.hp > 0 and u.type_ref in INFANTRY]
    if not friends:
        return None
    outgoing, firing = pressure(friends, foes)
    incoming, attackers = pressure(foes, friends)
    if not outgoing and not incoming:
        return None
    # Simultaneous volleys attrit both lines. Approximate six seconds in half-second increments.
    own, enemy = 1.0, 1.0
    loss = incoming / max(1, sum(map(life, friends))) / 12
    damage = outgoing / max(1, sum(map(life, foes))) / 12
    for _ in range(12):
        own, enemy = max(0.0, own - loss * enemy), max(0.0, enemy - damage * own)
    label = "risk" if own < 0.55 and enemy > own + 0.12 else "edge" if own > enemy + 0.22 and own > 0.45 else "close"
    return dict(
        outlook=label,
        size=len(friends),
        foes=len(foes),
        firing=firing,
        attackers=attackers,
        own_loss=round(1 - own, 3),
        enemy_loss=round(1 - enemy, 3),
        melee=sum(bool(e.combat and e.combat.ground_range <= 1.5) for e in foes),
        explosive=sum(e.type_ref == "zerg/baneling" for e in foes),
        casters=sum(e.type_ref in SPECIAL or kind(e) in {"disruptor", "high_templar"} for e in foes),
        ranged=sum(ranged(e) for e in foes),
        splash=sum(kind(e) in BLAST for e in foes),
        horizon=HORIZON,
    )


def forecast(
    memory: dict[str, Any], world: GameState, front: list[UnitInstance], center: Point2, home_threat: bool
) -> tuple[dict[str, Any] | None, bool]:
    now = world.game_time
    enemies = opponents(world, center)
    sample = estimate(front, enemies)
    # Measure the same cohort, including survivors who have left the group.
    # Enemy disappearance in fog is never counted as damage.
    pending = memory.get("_fight")
    if sample:
        # A few visible opponents at first contact give a lower bound on
        # enemy numbers. A favorable direct-fire estimate is not clearance.
        first = now - memory.get("last_fight", {}).get("at", -100) > 10
        sparse = sample["foes"] * 2 < sample["size"] and sample["own_loss"] < 0.2
        unknown = bool(first and sparse or sample["casters"] or sample["splash"] or first and sample["ranged"])
        sample["uncertain"] = unknown
        if unknown and sample["outlook"] == "edge":
            sample["outlook"] = "uncertain"
    if pending and now - pending["at"] >= HORIZON:
        memory.pop("_fight")
        current = {u.unit_ref: life(u) for u in world.units if u.owner == 0}
        cohort = pending["cohort"]
        actual = 1 - sum(min(hp, current.get(r, 0)) for r, hp in cohort.items()) / sum(cohort.values())
        if now - pending["at"] <= HORIZON + 1.5:
            memory["last_fight"] = dict(
                at=pending["at"],
                end=now,
                expected=pending["expected"],
                uncertain=pending["uncertain"],
                explosive=pending["explosive"],
                actual=round(actual, 3),
                lost=sum(ref not in current for ref in cohort),
                count=len(cohort),
                outlook=pending["outlook"],
                defense=pending["defense"],
                foes=pending["foes"],
                ranged=pending.get("ranged", 0),
                splash=pending.get("splash", 0),
                deployed=pending.get("deployed", 0),
                tanks=pending.get("tanks", 0),
            )
    if (
        sample
        and not pending
        and sample["size"] >= 4
        and sample["foes"] >= 2
        and (sample["attackers"] or sample["firing"])
    ):
        memory["_fight"] = dict(
            at=now,
            expected=sample["own_loss"],
            uncertain=sample["uncertain"],
            explosive=sample["explosive"],
            outlook=sample["outlook"],
            foes=sample["foes"],
            ranged=sample["ranged"],
            splash=sample["splash"],
            deployed=sum(u.owner == 0 and u.type_ref in SIEGED and u.pos.distance(center) < 12 for u in world.units),
            tanks=sum(
                u.owner == 0 and u.type_ref in SIEGED | {TANK} and u.pos.distance(center) < 12 for u in world.units
            ),
            defense=home_threat,
            cohort={u.unit_ref: life(u) for u in front if u.combat and u.hp > 0 and u.type_ref in INFANTRY},
        )
    # Require persistent, severe and corroborated danger to overrule the basic strength check.
    if home_threat or not sample or sample["outlook"] != "risk" or sample["own_loss"] < 0.62 or sample["foes"] < 3:
        memory.pop("_exposed", None)
        return sample, False
    since = memory.setdefault("_exposed", now)
    return sample, bool(now - since >= 0.5 and sample["attackers"] >= 2 and sample["foes"] >= 0.45 * len(front))
