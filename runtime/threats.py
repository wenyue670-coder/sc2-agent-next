"""Visible weapons and burst hazards. Scores rank threats; they do not invent DPS."""

from typing import Any

from game import GameState, GridPos, Point2, UnitInstance

BLAST = {
    "colossus",
    "siegetanksieged",
    "siege_tank_sieged",
    "lurker",
    "lurker_burrowed",
    "lurkermpburrowed",
    "high_templar",
    "disruptor",
    "ravager",
    "baneling",
    "widowmineburrowed",
    "archon",
    "infestor",
}
PROJECTILES = {"disruptorphased", "disruptor_phased"}
REACH = {
    "colossus": 9,
    "siegetanksieged": 13,
    "siege_tank_sieged": 13,
    "lurker": 10,
    "lurker_burrowed": 10,
    "lurkermpburrowed": 10,
    "disruptor": 13,
    "high_templar": 9,
    "ravager": 9,
    "liberatorag": 10,
    "infestor": 10,
    "widowmineburrowed": 5,
}
SIEGED = {"unknown/siegetanksieged", "terran/siege_tank_sieged"}
TANK = "terran/siege_tank"
Zone = tuple[str, Point2, float]


def kind(u: UnitInstance) -> str:
    return u.type_ref.split("/")[-1]


def ranged(u: UnitInstance) -> bool:
    return bool(kind(u) in REACH or u.combat and u.combat.ground_dps > 0 and u.combat.ground_range >= 6)


def visible(w: GameState, p: Point2) -> bool:
    layer = w.map_layers.get("visibility")
    return layer is None or (
        0 <= p.x < layer.width and 0 <= p.y < layer.height and layer.get(GridPos(int(p.x), int(p.y))) == 2
    )


def hazards(w: GameState) -> list[Zone]:
    zones = list(w.hazards)
    for u in w.units:
        if u.owner <= 0 or u.hp <= 0 or not visible(w, u.pos):
            continue
        if kind(u) in PROJECTILES:
            zones.append(("nova", u.pos, 2.6))
        elif kind(u) == "baneling":
            zones.append(("baneling", u.pos, 2.1))
    return zones


def warning(
    memory: dict[str, Any],
    now: float,
    tank: UnitInstance,
    foes: list[UnitInstance],
    anchor: Point2,
    fleet: list[UnitInstance],
) -> bool:
    """Stage a forward section briefly, leaving the rest mobile until in firing range."""
    if tank.pos.distance(anchor) > 9:
        return False
    targets = [e for e in foes if 12 < tank.pos.distance(e.pos) <= 18 and e.pos.distance(anchor) <= 18]
    if not targets or not (len(targets) >= 3 or any(ranged(e) or kind(e) in BLAST for e in targets)):
        return False
    point = min(targets, key=lambda e: tank.pos.distance(e.pos)).pos
    nearby = [u for u in fleet if u.type_ref in SIEGED | {TANK} and u.pos.distance(anchor) < 10]
    nearby.sort(key=lambda u: (u.pos.distance(point), u.unit_ref))
    if tank.unit_ref not in {u.unit_ref for u in nearby[: (len(nearby) + 1) // 2]}:
        return False
    key = "early:" + tank.unit_ref
    start = memory.get(key, -100.0)
    if now - start >= 12:
        memory[key] = start = now
    return bool(now - start < 3.2)
