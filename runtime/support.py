"""Escort the current infantry group using only observed targets and owned units."""

from math import isfinite
from typing import Any

from game import GameState, GridPos, Point2
from game.events import Intent
from planning.combined import SPECIAL

from .engagement import INFANTRY, dangerous
from .threats import visible, warning

SIEGED = {"unknown/siegetanksieged", "terran/siege_tank_sieged"}
TANK = "terran/siege_tank"
MED = "terran/medivac"


def probe_location(geometry: dict[str, Any], w: GameState, visited: dict[tuple[float, float], float]) -> Point2 | None:
    """Unseen possible starts from public map metadata. No inference of enemy occupancy."""
    start = geometry.get("player_start_location")
    vision = w.map_layers.get("visibility")
    if not start or not vision:
        return None
    home = Point2(start["x"], start["y"])
    options = []
    for raw in geometry.get("start_locations", ()):
        if isinstance(raw, dict):
            raw = (raw.get("x"), raw.get("y"))
        if not isinstance(raw, (list, tuple)) or len(raw) != 2 or not all(isinstance(v, (int, float)) for v in raw):
            continue
        point = Point2(*raw)
        if not all(isfinite(x) for x in point) or not (0 <= point.x < vision.width and 0 <= point.y < vision.height):
            continue
        key = (point.x, point.y)
        if home.distance(point) < 22 or vision.get(GridPos(int(point.x), int(point.y))) == 2:
            continue
        if w.game_time - visited.get(key, -1000) >= 120:
            options.append(point)
    return min(options, key=lambda x: (visited.get((x.x, x.y), -1000), -home.distance(x))) if options else None


def escort(p: Any, w: GameState, s: Any, prior: list[Intent]) -> list[Intent]:
    policy = s.variables.get("_arsenal")
    now = w.game_time
    if (
        not policy
        or not p.config.macro_enabled
        or policy["revision"] != p.control.revision
        or not 0 <= now - policy["now"] < 1
    ):
        return []
    memory = s.variables.setdefault("_support", {})
    if now < memory.get("next", 0):
        return []
    memory["next"] = now + 0.45
    timers = memory["timers"] = {k: t for k, t in memory.get("timers", {}).items() if t > now}
    unavailable = set(p.pool.user_leased) | {r for i in prior for r in i.unit_refs}
    group = next((slot.get("bound_group_id") for slot in s.ir.group_slots if slot["name"] == "main"), None)
    roster = {u.unit_ref for u in p.pool.group_units(group)} if group in p.groups.groups else set()
    diverted = set(s.variables.get("_field", {}).get("diverted", ()))
    own = [u for u in w.units if u.owner == 0 and u.unit_ref not in p.pool.user_leased and u.hp > 0]
    line = s.variables.get("_line", {})
    if line.get("active") != now:
        line = {}
    diverted.update(line.get("guards", ()))
    front = [u for u in own if u.unit_ref in roster - diverted and u.type_ref in INFANTRY]
    anchors = [
        b
        for b in w.buildings
        if b.owner == 0
        and b.type_ref in {"terran/command_center", "terran/orbital_command"}
        and b.placement.center is not None
    ]
    home = anchors[0].placement.center if anchors else None
    if not front and not home:
        return []
    if front:
        # Pick an actual unit close to the median; stray rallies must not pull the escort into fog.
        n = len(front) // 2
        center = Point2(sorted(u.pos.x for u in front)[n], sorted(u.pos.y for u in front)[n])
        anchor = min(front, key=lambda u: u.pos.distance(center)).pos
    else:
        assert home
        anchor = home
    hostiles = [u for u in w.units if u.owner > 0 and u.hp > 0 and visible(w, u.pos)]
    foes = [u for u in hostiles if dangerous(u)]
    ground = [u for u in foes if u.combat and not u.combat.flying]
    local = [u for u in foes if u.pos.distance(anchor) <= 14]
    cmd = s.variables.get("_battle", {}).get("decision", {}).get("command", {})
    retreat = s.active_step_id == "retreat" or cmd.get("mode") == "withdraw"
    destination = home if home and (retreat or not front) else anchor
    falling = line.get("phase") == "fallback"
    if falling:
        destination = Point2(*line["fall"]["rally"])
    result = []

    def issue(ref: str, kind: str, reason: str, delay: float, target: Any = None, ability: str = "") -> None:
        if ref in unavailable or ref in timers:
            return
        timers[ref] = now + delay
        result.append(
            Intent(
                kind=kind,
                unit_refs=(ref,),
                reason="escort_" + reason,
                target=target,
                params={"ability": ability} if ability else {},
            )
        )

    # Prefer known stealth contacts. Otherwise spend spare energy on an occupied front, not an unseen base.
    hidden = [
        e
        for e in hostiles
        if e.type_ref.split("/")[-1] in SPECIAL | {"lurkermpburrowed"} and e.pos.distance(anchor) < 16
    ]
    # Scan the victim of unexplained damage, never infer a hidden enemy tag or position.
    prior_hp = memory.get("hp", {}) if now - memory.get("sample", -10) < 1.5 else {}
    memory["hp"] = {u.unit_ref: u.hp for u in front}
    memory["sample"] = now
    unexplained = next(
        (
            u.pos
            for u in front
            if prior_hp.get(u.unit_ref, 0) - u.hp >= 24
            and u.pos.distance(anchor) < 9
            and not any("STIM" in flag for flag in u.flags)
            and not any(e.pos.distance(u.pos) < 15 for e in foes)
            and not any(
                b.owner > 0 and b.placement.center and b.placement.center.distance(u.pos) < 13 for b in w.buildings
            )
        ),
        None,
    )
    if (hidden or len(local) >= 3 or unexplained) and now >= memory.get("scan", 0):
        for cc in anchors:
            tag = cc.building_ref
            if cc.type_ref != "terran/orbital_command" or tag in unavailable or tag in timers:
                continue
            if cc.production.get("energy", 0) < (50 if hidden or unexplained or policy["detection"] else 85):
                continue
            point = (
                min(hidden, key=lambda e: e.pos.distance(anchor)).pos
                if hidden
                else unexplained or min(local, key=lambda e: e.pos.distance(anchor)).pos
            )
            issue(tag, "use_ability", "scan", 2, point, "SCANNERSWEEP_SCAN")
            memory["scan"] = now + 13
            break
    if (
        not local
        and not retreat
        and not policy.get("danger")
        and not policy.get("intel", True)
        and now >= memory.get("scan", 0)
        and now >= memory.get("probe", 0)
    ):
        for cc in anchors:
            tag = cc.building_ref
            if (
                cc.type_ref != "terran/orbital_command"
                or tag in timers
                or tag in unavailable
                or cc.production.get("energy", 0) < 100
            ):
                continue
            history = memory.setdefault("probes", {})
            probe = probe_location(getattr(p.port, "map_geometry", None) or {}, w, history)
            if probe:
                issue(tag, "use_ability", "probe", 2, probe, "SCANNERSWEEP_SCAN")
                memory["scan"] = now + 3
                memory["probe"] = now + 60
                history[(probe.x, probe.y)] = now
            break
    hurt = [u for u in front if u.hp_ratio < 0.99]
    healing: set[str] = set()
    fleet = [
        u
        for u in own
        if u.unit_ref in p.pool.free and u.unit_ref not in unavailable and u.type_ref in SIEGED | {MED, TANK}
    ]
    for u in fleet:
        ref = u.unit_ref
        early = u.type_ref == TANK and not retreat and bool(front) and warning(memory, now, u, ground, anchor, fleet)
        # A new firing opportunity can interrupt a march, never an ongoing morph.
        if (
            ref in timers
            and u.type_ref == TANK
            and memory.get("march:" + ref) == timers[ref]
            and (early or any(3 <= u.pos.distance(e.pos) <= 13 for e in ground))
        ):
            timers.pop(ref)
        if ref in timers:
            continue
        gap = u.pos.distance(destination)
        if u.type_ref == MED:
            patients = [
                x for x in hurt if x.unit_ref not in healing and x.pos.distance(u.pos) < 6 and (not retreat or gap < 9)
            ]
            if patients and u.production.get("energy", 0) >= 3:
                patient = min(patients, key=lambda v: v.hp_ratio)
                healing.add(patient.unit_ref)
                if not any(
                    str(o.get("target_tag")) == patient.unit_ref and "HEAL" in str(o.get("ability", ""))
                    for o in u.orders
                ):
                    issue(ref, "use_ability", "heal", 1.2, patient.unit_ref, "MEDIVACHEAL_HEAL")
            elif gap > 4.5:
                issue(ref, "move", "follow", 1.25, destination)
            continue
        near = [e for e in ground if e.pos.distance(u.pos) <= 13]
        structure = not retreat and any(
            b.owner > 0 and b.placement.center and 3 <= u.pos.distance(b.placement.center) <= 12.5 for b in w.buildings
        )
        can_shoot = bool(structure or any(e.pos.distance(u.pos) >= 2.5 for e in near))
        slot = line.get("holders", {}).get(ref)
        if slot:
            pos = Point2(*slot)
            approaching = falling and u.pos.distance(destination) > 16 and u.pos.distance(Point2(*line["base"])) > 19
            if approaching and line["fall"].get("approach"):
                station = Point2(*line["fall"]["approach"])
                if u.pos.distance(station) < u.pos.distance(destination):
                    pos = station
            arrived = u.pos.distance(pos) <= 3.5
            if u.type_ref in SIEGED:
                if not arrived and not can_shoot and not any(e.pos.distance(u.pos) < 12 for e in ground):
                    issue(ref, "use_ability", "unsiege", 3, None, "UNSIEGE_UNSIEGE")
            elif arrived or (approaching or not falling) and can_shoot and u.pos.distance(Point2(*line["base"])) < 19:
                issue(ref, "use_ability", "entrench", 3, None, "SIEGEMODE_SIEGEMODE")
            else:
                issue(ref, "move" if falling and not approaching else "attack", "battery", 1.8, pos)
                memory["march:" + ref] = timers[ref]
            continue
        if u.type_ref in SIEGED:
            if can_shoot:
                memory["fire:" + ref] = now
            if (retreat and gap > 9) or (not can_shoot and now - memory.get("fire:" + ref, -10) > 3):
                issue(ref, "use_ability", "unsiege", 3, None, "UNSIEGE_UNSIEGE")
        elif early and not can_shoot:
            issue(ref, "use_ability", "predeploy", 3, None, "SIEGEMODE_SIEGEMODE")
            memory["fire:" + ref] = now + 1.5
        elif (
            can_shoot
            and (not retreat or gap < 9)
            and (
                structure
                or len(near) >= 2
                or any(e.type_ref.split("/")[-1] in SPECIAL or (e.combat and e.combat.ground_range >= 3) for e in near)
            )
        ):
            issue(ref, "use_ability", "siege", 3, None, "SIEGEMODE_SIEGEMODE")
        elif gap > 4:
            issue(ref, "move" if retreat else "attack", "rejoin", 1.8, destination)
            memory["march:" + ref] = timers[ref]
    if (
        not falling
        and policy["stim"]
        and len(local) >= 3
        and not retreat
        and any(u.type_ref == MED and u.pos.distance(anchor) < 10 for u in fleet)
    ):
        for u in front:
            if (
                u.hp_ratio >= 0.82
                and not any("STIM" in f for f in u.flags)
                and any(u.pos.distance(e.pos) < 6 for e in local)
            ):
                kind = "MARINE" if u.type_ref == "terran/marine" else "MARAUDER"
                issue(u.unit_ref, "use_ability", "stim", 13, None, "EFFECT_STIM_" + kind)
    return result
