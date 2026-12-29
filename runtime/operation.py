"""One wave-level decision before Flow, field detachments and support issue orders."""

from collections.abc import Callable
from typing import Any

from game import GameState, Point2, UnitInstance
from game.approach import approaching

from .battle_sight import point as _point
from .engagement import dangerous
from .fire_zones import exposure, observed
from .flank import safe_step
from .threats import visible


def begin(state: Any, memory: dict[str, Any], now: float, enabled: bool) -> dict[str, Any]:
    """Never carry a maneuver through a takeover, clock reset or disabled campaign."""
    a = state.variables.get("_arsenal") or {}
    op: dict[str, Any] = memory.get("operation", {})
    running = enabled and bool(a) and 0 <= now - a.get("now", -10) < 1
    if op and (not running or op["revision"] != a.get("revision") or now < op["now"]):
        memory.pop("operation", None)
        memory.pop("maneuver", None)
        memory.pop("goal", None)
        memory["reserve_refs"] = []
        op = {}
    if not running:
        return {}
    if not op:
        op = memory["operation"] = {"revision": a.get("revision")}
    op["now"] = now
    op["alarm"] = "none"
    return op


def recall(
    op: dict[str, Any], world: GameState, alarm: bool, imminent: bool, goal: Point2, home: Point2, phase: str
) -> tuple[bool, Point2]:
    if not op:
        return alarm, goal
    now = world.game_time
    last = op.get("station")
    # Only a living base can keep a station assignment. An alarm at a new, exposed hall wins.
    stations = [
        b.placement.center
        for b in world.buildings
        if b.owner == 0
        and b.hp > 0
        and b.placement.center
        and b.type_ref in {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}
    ]
    if last and not any(b.distance(Point2(*last)) <= 4 for b in stations):
        last = None
        op.pop("station", None)
        op.pop("secure_until", None)
    if alarm:
        distances = [
            u.pos.distance(goal)
            for u in world.units
            if u.owner > 0 and u.hp > 0 and dangerous(u) and visible(world, u.pos) and u.pos.distance(goal) < 30
        ]
        urgent = imminent or any(x <= 17 for x in distances) or len(distances) >= 3
        since = op.setdefault("alert_since", now)
        # Do not chase old coordinates for the entire enemy-memory lifetime.
        if distances or imminent:
            op["seen"] = now
        elif phase == "attack" and now - op.get("seen", -100) > 5:
            alarm = False
        if alarm and not last and phase == "attack" and not urgent and now - since < 1.5:
            op["alarm"] = "confirm"
            return False, goal
        if alarm:
            if last and not urgent and now - op.get("changed", -100) < 4:
                goal = Point2(*last)
            if last != list(goal):
                op["changed"] = now
                op.pop("secure_until", None)
            # Hold a confirmed raid through a brief break in sight. A second wave
            # should not turn the entire column around twice on the same approach.
            if urgent and (len(distances) >= 3 or imminent or now - op.get("released", -100) < 13):
                op["secure_until"] = now + 12
            op.update(station=list(goal), alarm="urgent" if urgent else "confirmed")
            return True, goal
    op.pop("alert_since", None)
    if last and (now - op.get("seen", -100) < 4 or now < op.get("secure_until", 0)):
        op["alarm"] = "hold"
        return True, Point2(*last)
    if last:
        op["released"] = now
    op.pop("station", None)
    op.pop("secure_until", None)
    return False, goal


def column_anchor(front: list[UnitInstance]) -> Point2 | None:
    """Assess a split army where its largest group actually stands."""
    n = len(front)
    if n < 6:
        return None
    mid = Point2(sorted(u.pos.x for u in front)[n // 2], sorted(u.pos.y for u in front)[n // 2])
    if sum(u.pos.distance(mid) <= 12 for u in front) >= n * 0.65:
        return None
    return densest(front, mid)


def densest(front: list[UnitInstance], mid: Point2) -> Point2:
    return min(
        front, key=lambda u: (-sum(t.pos.distance(u.pos) < 10 for t in front), u.pos.distance(mid), u.unit_ref)
    ).pos


def rally_point(op: dict[str, Any], front: list[UnitInstance], quiet: bool) -> Point2 | None:
    """Close a split column on an occupied point without sending the vanguard back to base."""
    now = op["now"]
    if not quiet or len(front) < 8:
        op.pop("join", None)
        return None
    n = len(front)
    mid = Point2(sorted(u.pos.x for u in front)[n // 2], sorted(u.pos.y for u in front)[n // 2])
    near = sum(u.pos.distance(mid) <= 12 for u in front)
    join = op.get("join")
    if join:
        if now - join["at"] < 4.5 and near < 0.8 * n:
            return Point2(*join["point"])
        op.pop("join")
    if near >= n * 0.7 or now < op.get("next_join", 0):
        return None
    # A midpoint can be over a cliff. Pick the densest real knot of infantry.
    point = densest(front, mid)
    op.update(join=dict(point=list(point), at=now), next_join=now + 20)
    return point


def viable_turn(
    w: GameState, center: Point2, info: dict[str, Any], sample: dict[str, Any], front: list[UnitInstance]
) -> bool:
    """Allow a short exit from a projected arc only when the next step is safer."""
    if not info.get("leg") or info.get("maneuver") not in {"flank", "switch", "continue"}:
        return False
    if sample.get("own_loss", 0) >= 0.45 or sample.get("attackers", 0) > max(1, len(front) // 8):
        return False
    if len(front) < 6 or sum(u.hp_ratio for u in front) < len(front) * 0.68:
        return False
    step = Point2(*info["leg"])
    zones = observed(w, center, step)
    if not safe_step(center, step, zones):
        return False
    if not zones:
        return not sample.get("attackers") and not sample.get("melee")
    before = exposure(center, zones)
    if before > 0:
        return exposure(step, zones) < before
    # Receding or skirting the threat, not advancing directly into a melee screen.
    return min(step.distance(z.center) - z.reach for z in zones) >= 2 and not sample.get("attackers")


def arbitrate(
    op: dict[str, Any],
    memory: dict[str, Any],
    w: GameState,
    phase: str,
    front: list[UnitInstance],
    center: Point2,
    goal: Point2,
    home: Point2,
    defend: bool,
    info: dict[str, Any],
    sample: dict[str, Any] | None,
    exposed: bool,
    own: float,
    enemy: float,
    damaged: bool,
) -> tuple[bool, Point2]:
    """Finalize once. A route can yield to safety, but cannot issue alongside withdrawal."""
    now = w.game_time
    outmatched = enemy > own * 1.2 and enemy > 0
    forced = exposed or info.get("disengage", False)
    withdraw = not defend and (forced or outmatched)
    if not op:
        return withdraw, goal
    sample = sample or {}
    if phase != "attack" or defend or not outmatched:
        op.pop("risk_since", None)
    reason = "objective"
    mode = "advance" if phase == "attack" else phase
    if defend:
        mode, reason = "defend", op["alarm"]
        op.pop("join", None)
        # An army under fire on the far side of the map must first break contact.
        # When already near the base, local perimeter commands own the response.
        # A damaged column can straddle the perimeter or switch between two halls.
        # Hand off once inside, and leave only beyond a wider outer radius.
        cutoff = 39 if op.get("mode") == "defend" else 31
        remote = min(center.distance(goal), center.distance(home)) > cutoff
        if remote and (phase == "retreat" or outmatched and (damaged or sample.get("own_loss", 0) > 0.48)):
            mode, reason = "withdraw", "disengage_to_home"
            withdraw = True
    elif phase == "attack":
        if len(front) <= 3 or damaged and sum(u.hp_ratio for u in front) < 0.5 * len(front):
            forced = withdraw = True
        if outmatched and not forced:
            since = op.setdefault("risk_since", now)
            # No new grace interval at each waypoint. Recheck exposure on every frame.
            if (
                now - since < 3.25
                and enemy <= own * 1.65
                and not damaged
                and viable_turn(w, center, info, sample, front)
            ):
                withdraw = False
                reason = "safe_turn"
                info["turn"] = True
            elif (
                now - since < 0.85
                and not damaged
                and not sample.get("attackers")
                and not sample.get("melee")
                and enemy <= own * 1.42
                and not info.get("leg")
            ):
                withdraw = False
                reason = "confirm_pressure"
        if withdraw:
            mode, reason = "withdraw", "predicted_break" if exposed else "no_exit" if forced else "outmatched"
        elif info.get("leg"):
            mode = info["maneuver"]
        quiet = not (
            withdraw
            or enemy
            or damaged
            or info.get("leg")
            or info.get("focus_ref")
            or info.get("redirected")
            or info.get("objective_status", "").startswith("sweep")
        )
        hold = rally_point(op, front, quiet)
        if hold is not None:
            goal = hold
            mode, reason = "assemble", "split_column"
    if phase == "retreat" and mode != "defend":
        mode = "withdraw"
    if phase == "regroup" and not defend:
        withdraw = False
    if mode == "withdraw":
        goal = home
        memory["goal_kind"] = "withdraw"
        op.pop("interrupted", None)
        op.pop("join", None)
        for k in ("turn", "pull", "leg", "maneuver", "destination", "focus_ref"):
            info.pop(k, None)
    if mode != op.get("mode"):
        op.update(mode=mode, since=now)
    info["command"] = dict(
        mode=mode, reason=reason, since=op["since"], alarm=op["alarm"], power_ratio=round(enemy / max(1, own), 2)
    )
    return bool(withdraw), goal


def alarm_target(
    world: GameState,
    memory: dict[str, Any],
    observed: dict[str, Any],
    home: Point2,
    destination: Point2,
    adaptive_targeting: bool,
    enemy_power: Callable[..., float],
    state: Any,
    op: dict[str, Any],
) -> tuple[bool, Point2, bool, int]:
    now = world.game_time
    # React before crossing the existing perimeter only if a visible group
    # with ground weapons is on course to reach it within six game seconds.
    contacts = (
        approaching(
            memory.setdefault("_approach", {}),
            now,
            (u for u in world.units if u.combat is not None and u.combat.ground_dps > 0),
            [(home.x, home.y)],
            28,
        )
        if adaptive_targeting
        else {}
    )
    closing = [ref for ref, seconds in contacts.items() if seconds <= 6 and ref in observed]
    imminent = len(closing) >= 2 and sum(observed[ref]["power"] for ref in closing) >= 65
    home_threat = adaptive_targeting and (enemy_power(home, 28) >= 65 or imminent)
    goal = home if home_threat else destination
    # An attack on the natural can be outside the original 28-tile perimeter.
    # Use real foundations, not the name of a proposed expansion or an empty site.
    if adaptive_targeting and enemy_power(home, 16) < 65:
        halls = [
            b.placement.center
            for b in world.buildings
            if b.owner == 0
            and b.type_ref in {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}
            and b.placement.center is not None
        ]
        if len(halls) >= 2:
            threatened = [p for p in halls if p.distance(home) >= 14 and enemy_power(p, 22) >= 65]
            if state.variables.get("_arsenal") and not threatened and not home_threat:
                outer = [p for p in halls if p.distance(home) >= 14]
                approaching_outer = approaching(
                    memory.setdefault("_outer_approach", {}),
                    now,
                    (u for u in world.units if u.combat and u.combat.ground_dps > 0),
                    [(p.x, p.y) for p in outer],
                    22,
                )
                for station in outer:
                    near = [
                        r
                        for r, eta in approaching_outer.items()
                        if eta <= 7 and r in observed and _point(observed[r]).distance(station) <= 45
                    ]
                    if len(near) >= 3 and sum(observed[r]["power"] for r in near) >= 80:
                        threatened.append(station)
                        imminent = True
                        break
            if threatened:
                goal = max(threatened, key=lambda p: enemy_power(p, 22))
                home_threat = True
    defend, station = recall(op, world, home_threat, imminent, goal, home, state.active_step_id)
    return defend, station if defend else destination, imminent and defend, len(closing)


def resume_objective(
    op: dict[str, Any],
    memory: dict[str, Any],
    home_threat: bool,
    attacking: bool,
    home: Point2,
    goal: Point2,
    local_enemy: float,
    own_power: float,
    enemy_power: Callable[[Point2], float],
) -> Point2:
    """Reacquire a recent strategic objective, never an abandoned intermediate waypoint."""
    now = op.get("now", 0)
    if op:
        prev = memory.get("decision") or {}
        if home_threat and memory.get("goal_kind") == "attack" and attacking:
            original = prev.get("destination") or memory.get("goal")
            if original and Point2(*original).distance(home) > 30:
                op["interrupted"] = (now, original)
        elif not home_threat and op.get("interrupted"):
            when, target = op.pop("interrupted")
            resume = Point2(*target)
            if attacking and 0 <= now - when < 13 and local_enemy == 0 and own_power > enemy_power(resume) * 1.5:
                goal = resume
                op["resumed"] = now
    return goal
