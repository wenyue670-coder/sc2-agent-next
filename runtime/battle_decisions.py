"""Infantry decisions from observed local strength and the previous wave's loss.

Memory belongs to one StrategyRuntimeState, so cancellation, replacement and reload
rollback use the existing strategy lifetime. No global or cross-game policy state.
"""

from math import ceil
from typing import Any

from flow.atoms import EvaluationContext
from game import Point2

from .battle_contact import contact_focus
from .battle_objectives import refresh_objective
from .battle_pursuit import pursue_visible_economy
from .battle_sight import point as _point
from .battle_sight import track
from .battle_strength import effective_power, main_body
from .command_posture import rally_required
from .engagement import forecast, intruder
from .flank import clearing
from .live_tactical import region_center_or_none
from .maneuver import advance
from .objective_director import direct_attack
from .operation import alarm_target, arbitrate, begin, column_anchor, resume_objective
from .recovery import required_force, track_wave
from .strategy_state import StrategyRuntimeState
from .withdrawal import ready_to_regroup

MAX_ARMY_TARGET = 60


def _region(ctx: EvaluationContext, name: str) -> Point2 | None:
    point = ctx.tactical.region_center(name) if ctx.tactical is not None else None
    return point if isinstance(point, Point2) else None


def battle_parameters(
    state: StrategyRuntimeState,
    ctx: EvaluationContext,
    *,
    adaptive_battle: bool = True,
    adaptive_targeting: bool = True,
    adaptive_composition: bool = True,
    refresh_objectives: bool = True,
) -> dict[str, Any]:
    params = dict(ctx.params)
    if state.ir.source.get("strategy_id") != "sustain_push":
        return params
    params.update(
        _battle_ready=True,
        _battle_withdraw=False,
        _battle_required=params.get("min_marines", 8),
        _battle_focus_ref=None,
        _battle_intercept=None,
    )
    if not params.get("adaptive", True) or not adaptive_battle:
        return params
    memory: dict[str, Any] = state.variables.setdefault("_battle", {})
    now, world = ctx.game_state.game_time, ctx.game_state
    home = _region(ctx, "main_base")
    destination = _region(ctx, "enemy_base")
    if home is None or destination is None or ctx.catalog is None:
        params.update(_battle_ready=False)
        return params
    front = [u for u in world.units if u.owner == 0 and u.unit_ref in ctx.groups.get("main", [])]
    op = begin(state, memory, now, adaptive_targeting and refresh_objectives)
    held = set(memory.get("reserve_refs", ())) if state.active_step_id == "attack" else set()
    mobile = [u for u in front if u.unit_ref not in held] or front
    anchor = main_body(mobile) if adaptive_targeting and state.active_step_id == "attack" else None
    if op and not anchor and state.active_step_id == "attack":
        anchor = column_anchor(mobile)
    if held and not anchor and mobile:
        anchor = Point2(sum(u.pos.x for u in mobile) / len(mobile), sum(u.pos.y for u in mobile) / len(mobile))
    center = anchor or ctx.group_center("main") or home
    observed = track(memory, world, ctx.catalog, adaptive_composition)

    def enemy_power(point: Point2, radius: float = 19) -> float:
        return float(
            sum(
                r["power"] * (1.15 if now - r["time"] > 1 else 1.0)
                for r in observed.values()
                if point.distance(_point(r)) <= radius
            )
        )

    present = [u for u in mobile if anchor is None or u.pos.distance(anchor) <= 22]
    own_power = sum(effective_power(u, ctx.catalog) for u in present)
    if state.variables.get("_arsenal") and present:
        from .support import SIEGED, TANK

        own_power += sum(
            effective_power(u, ctx.catalog)
            for u in world.units
            if u.owner == 0
            and u.type_ref in SIEGED | {TANK}
            and u.pos.distance(center) <= 11
            and u.unit_ref in state.variables["_arsenal"].get("free_tanks", ())
        )
    local_enemy = enemy_power(center)
    entering_attack = track_wave(state, memory, world, front, own_power, local_enemy, adaptive_targeting)
    failed = memory.get("failed_waves", 0)
    required = max(int(params.get("min_marines", 8)), int(memory.get("required", 0)))
    # A growing reserve is brought into the next wave rather than waiting forever
    # behind four surviving soldiers at an already cleared objective.
    reserves = sum(
        u.owner == 0
        and u.type_ref in {"terran/marine", "terran/marauder"}
        and u.unit_ref not in ctx.groups.get("main", [])
        for u in world.units
    )
    home_threat, goal, imminent, closing = alarm_target(
        world, memory, observed, home, destination, adaptive_targeting, enemy_power, state, op
    )
    if adaptive_targeting and not home_threat:
        candidates = [
            r
            for r in observed.values()
            if not r.get("position_disconfirmed", False)
            and (r["building"] or r["type"].endswith(("/drone", "/scv", "/probe")))
        ]
        if candidates:
            failed_goal = memory.get("failed_goal")

            def score(r: dict[str, Any]) -> float:
                point = _point(r)
                repeat = 40 if failed_goal and point.distance(Point2(*failed_goal)) < 12 else 0
                return float(enemy_power(point) + 0.25 * center.distance(point) + repeat - (20 if r["building"] else 0))

            goal = _point(min(candidates, key=score))
    goal = resume_objective(
        op,
        memory,
        home_threat,
        state.active_step_id == "attack" and not entering_attack,
        home,
        goal,
        local_enemy,
        own_power,
        enemy_power,
    )
    if not home_threat and held:
        front = mobile
    proposed_goal = goal
    # Freeze ordinary targets for each wave; home defense can interrupt immediately.
    if (
        state.active_step_id == "attack"
        and not entering_attack
        and adaptive_targeting
        and not home_threat
        and memory.get("goal_kind") == "attack"
        and memory.get("goal")
    ):
        goal = Point2(*memory["goal"])
    objective_info: dict[str, Any] = {}
    damaged = ctx.slot_has_event("main", "took_damage")
    if damaged:
        memory["_pursuit_damage_at"] = now
    may_update = (
        refresh_objectives
        and adaptive_targeting
        and not home_threat
        and state.active_step_id == "attack"
        and bool(front)
        and not damaged
        and not memory.get("maneuver", {}).get("route")
        and op.get("resumed") != now
    )
    local_contacts = [r for r in observed.values() if center.distance(_point(r)) <= 19]
    unsupported_only = (
        bool(local_contacts)
        and len(front) >= 4
        and all(
            r.get("position_disconfirmed", False) or (r.get("noncombat_flyer", False) and r["time"] == now)
            for r in local_contacts
        )
        and sum(u.hp_ratio for u in front) / len(front) >= 0.5
        and own_power >= local_enemy * 1.3
        and now - memory.get("_pursuit_damage_at", float("-inf")) >= 5
    )
    focus = (
        contact_focus(memory, world, front, center, goal, observed, ctx.catalog)
        if may_update and not entering_attack
        else None
    )
    if not may_update:
        memory.pop("_contact_focus", None)
    pursuit = (
        pursue_visible_economy(memory, world, front, center, goal, observed, ctx.catalog)
        if may_update and not entering_attack and focus is None
        else None
    )
    if focus is not None:
        params["_battle_focus_ref"] = focus
        objective_info = {
            "objective_status": "focus_observed_contact",
            "focus_ref": focus,
            "evaluated_objective": list(goal),
            "objective_visible_empty": False,
        }
    elif pursuit is not None:
        goal, objective_info = pursuit
    elif may_update and (local_enemy == 0 or unsupported_only):
        goal, objective_info = refresh_objective(
            memory, world, front, center, home, goal, proposed_goal, observed, ctx.tactical
        )
    elif "_objective" in memory:
        memory["_objective"]["arrived_since"] = None
    if adaptive_targeting and refresh_objectives:
        goal = direct_attack(
            memory,
            world,
            ctx.tactical,
            front,
            center,
            home,
            goal,
            objective_info,
            enemy_power,
            own_power,
            may_update and focus is None and pursuit is None,
            contact_power=0.0 if unsupported_only else local_enemy,
        )
    if adaptive_targeting and refresh_objectives and (state.variables.get("_arsenal") or memory.get("maneuver")):
        goal = advance(
            memory,
            world,
            ctx.tactical,
            home,
            center,
            goal,
            present,
            own_power,
            enemy_power,
            objective_info,
            enabled=bool(
                state.variables.get("_arsenal") and state.active_step_id == "attack" and not home_threat and not focus
            ),
            can_search=bool(
                may_update
                and not pursuit
                and own_power >= max(1, local_enemy * 2)
                and sum(u.hp_ratio for u in present) >= len(present) * 0.65
            ),
        )
    endpoint = Point2(*objective_info["destination"]) if objective_info.get("maneuver") else goal
    if state.active_step_id == "attack" and (home_threat or center.distance(endpoint) <= 20):
        memory["traversing"] = False
    memory["goal"] = [goal.x, goal.y]
    memory["goal_kind"] = "defend" if home_threat else "attack"
    objective_enemy = enemy_power(goal)
    knowledge = (
        "unseen" if not observed else ("current" if any(now - r["time"] <= 1 for r in observed.values()) else "memory")
    )
    # Keep the opening force together until the first defensive screen
    # is present. A home incursion still interrupts immediately below.
    campaign = state.variables.get("_campaign") or {}
    if (
        adaptive_targeting
        and campaign.get("prepare")
        and campaign["since"] <= now < campaign["until"]
        and state.active_step_id == "regroup"
        and now < 250
        and not memory.get("attack_since")
    ):
        required = max(required, 22)
    original_required = required
    shadow = required
    if adaptive_targeting:
        unsafe = bool(home_threat or damaged or local_enemy > 0 or objective_enemy > 0)
        minimum = int(params.get("min_marines", 8))
        required = required_force(state, world, original_required, minimum, unsafe)
        shadow = (
            required_force(state, world, original_required, minimum, unsafe, shadow=True)
            if state.variables.get("_rebuild")
            else required
        )
    ready = len(front) >= required and now >= memory.get("cooldown_until", 0)
    reason = "probe_unseen" if knowledge == "unseen" else "advantage"
    if not ready:
        reason = "reinforce_after_losses" if failed else "assemble_wave"
    if objective_enemy and own_power < objective_enemy * 1.3:
        ready, reason = False, "assemble_against_observed_force"
    if op and state.active_step_id == "regroup" and local_enemy > own_power * 1.2:
        ready, reason = False, "secure_rally"
    if home_threat:
        required, ready, reason = 3, len(front) >= 3, "defend_home"
        params["_battle_intercept"] = intruder(world, goal, center, len(front))
    exchange, exposed = forecast(memory, world, present, center, home_threat) if adaptive_targeting else (None, False)
    outmatched = local_enemy > own_power * 1.2 and local_enemy > 0
    if (
        not op
        and outmatched
        and not exposed
        and clearing(world, center, objective_info, memory, own_power, local_enemy)
    ):
        objective_info["turn_clearance"] = True
        outmatched = False
    back = region_center_or_none(ctx.tactical, "ramp") or home
    if op:
        withdraw, goal = arbitrate(
            op,
            memory,
            world,
            state.active_step_id,
            mobile,
            center,
            goal,
            back,
            home_threat,
            objective_info,
            exchange,
            exposed,
            own_power,
            local_enemy,
            damaged,
        )
        command = objective_info["command"]["mode"]
        if op.get("resumed") == now:
            objective_info["command"]["resumed"] = True
        if command == "withdraw":
            params["_battle_focus_ref"] = params["_battle_intercept"] = None
        elif command == "defend" and not params["_battle_intercept"]:
            params["_battle_intercept"] = goal
    else:
        withdraw = not home_threat and (outmatched or exposed or objective_info.get("disengage", False))
    if withdraw:
        if "maneuver" in memory:
            if memory["maneuver"].pop("route", None):
                objective_info["route_cancel"] = "withdraw"
            if state.active_step_id == "attack" and memory["maneuver"].get("crossing"):
                memory["maneuver"]["crossing"]["retreated"] = True
        reason = "local_force_disadvantage"
    elif (
        state.active_step_id == "attack"
        and reserves >= 8
        and now - memory.get("attack_since", now) >= 45
        and local_enemy == 0
        and not home_threat
        and not ctx.slot_has_event("main", "took_damage")
    ):
        reason = "reinforce_forward"
    required = rally_required(state, ctx, home_threat or withdraw, required, len(front), ready)
    if ready and len(front) < required:
        ready, reason = False, "command_assemble"
    gathered = 0
    ramp = None
    reform = False
    if adaptive_targeting and state.active_step_id in {"regroup", "retreat"}:
        rally = back
        ramp = list(rally)
        gathered = sum(u.pos.distance(rally) <= 12 for u in front)
        if gathered < ceil(len(front) * 0.7):
            reform = ready_to_regroup(state, world, rally, front, required, home_threat or withdraw or damaged)
        if reform and not memory.get("decision", {}).get("reform"):
            memory["early_regroups"] = memory.get("early_regroups", 0) + 1
        params["_battle_reform"] = reform
        need = ceil(len(front) * 0.7)
        if state.active_step_id == "regroup":
            need = max(need, min(required, len(front)))
        params["_battle_rallied"] = bool(front) and gathered >= need
    memory["decision"] = {
        "rallied": gathered,
        "ramp": ramp,
        "reform": reform,
        "time": now,
        "reason": reason,
        "knowledge": knowledge,
        "own_power": round(own_power, 2),
        "in_formation": len(present),
        "local_enemy_power": round(local_enemy, 2),
        "exchange": exchange,
        "predicted_break": exposed,
        "objective_enemy_power": round(objective_enemy, 2) if knowledge != "unseen" else None,
        "required_wave": required,
        "original_required": original_required,
        "rule_required": shadow,
        "rebuild_mode": (state.variables.get("_rebuild") or {}).get("mode"),
        "approach_loss": memory.get("approach_loss", 0),
        "can_finish": adaptive_targeting and refresh_objectives,
        "approaching_home": closing,
        "early_defense": imminent,
        "intercept": params["_battle_intercept"] is not None,
        "failed_waves": failed,
        "outmatched_waves": memory.get("outmatched_waves", 0),
        "composition": "marine_marauder"
        if adaptive_composition and now <= memory.get("anti_armor_until", -1)
        else "marine",
        "target": [goal.x, goal.y],
        **objective_info,
    }
    params.update(_battle_ready=ready, _battle_required=required, _battle_withdraw=withdraw, _battle_target=goal)
    return params
