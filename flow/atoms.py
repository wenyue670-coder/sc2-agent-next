"""Atom catalog and JSON-AST evaluation for Flow steps (spec-003).

Only atoms listed here are accepted by the compiler.  New atoms are additive;
removing/renaming an atom requires a schema version bump.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, cast

from game.coordinates import Point2
from game.state import GameState

PREDICATE_OPS = {
    "group_count",
    "arrived",
    "distance_between",
    "group_center_in_region",
    "group_hp_ratio",
    "engaged",
    "under_attack",
    "enemy_count_near",
    "enemy_visible_in",
    "has_building",
    "has_ready_base",
    "unit_count",
    "game_time",
    "strategy_elapsed",
    "step_elapsed",
    "timer_elapsed",
    "event_occurred",
    "user_cancel",
    "group_center",
    "region_center",
    "enemy_center",
    "damaged_by",
    "distance",
    "param",
    "const",
    "coalesce",
    "and",
    "or",
    "not",
    "==",
    "!=",
    "<",
    "<=",
    ">",
    ">=",
}

ACTION_OPS = {
    "set_local",
    "set_variable",
    "start_timer",
    "stop_timer",
    "clear_event",
    "exit_step",
    "exit_strategy",
    "group_action",
}

KNOWN_ACTIONS = {
    "move_to",
    "attack_move_to",
    "hold_position",
    "follow",
    "focus_fire",
    "load",
    "unload",
    "use_ability",
    "patrol",
    "stop",
}

# ---------------------------------------------------------------------------
# Atom data dependency contract (004 remediation, phase 3)
# ---------------------------------------------------------------------------
# Which EvaluationContext fields each atom actually reads.  The authoritative table with
# the live supply status lives in docs/spec/003-step-schema-and-atom-catalog.md; this
# constant is its executable encoding, and tests/flow/test_atom_data_deps.py keeps the
# two in sync and asserts that every field marked "supplied" really is supplied by the
# live path.  An atom whose data is not supplied is not a bug per se - a silent, wrong
# answer is - so the contract names the degraded semantics instead of hiding it.
ATOM_DATA_DEPS: dict[str, frozenset[str]] = {
    # structural / pure
    "const": frozenset(),
    "coalesce": frozenset(),
    "and": frozenset(),
    "or": frozenset(),
    "not": frozenset(),
    "==": frozenset(),
    "!=": frozenset(),
    "<": frozenset(),
    "<=": frozenset(),
    ">": frozenset(),
    ">=": frozenset(),
    "distance": frozenset(),
    "param": frozenset({"params"}),
    # group / unit state
    "group_count": frozenset({"groups", "unit_refs_by_type"}),
    "group_center": frozenset({"groups", "game_state.units"}),
    "group_hp_ratio": frozenset({"groups", "game_state.units"}),
    "distance_between": frozenset({"groups", "game_state.units"}),
    "arrived": frozenset({"groups", "game_state.units"}),
    "unit_count": frozenset({"game_state.units"}),
    # spatial
    "region_center": frozenset({"tactical"}),
    "group_center_in_region": frozenset({"groups", "game_state.units", "tactical"}),
    # enemy
    "enemy_center": frozenset({"enemy_unit_positions"}),
    "enemy_count_near": frozenset({"enemy_unit_positions"}),
    "enemy_visible_in": frozenset({"enemy_unit_positions", "tactical"}),
    # world / production
    "has_building": frozenset({"game_state.buildings"}),
    "has_ready_base": frozenset({"game_state.buildings", "catalog"}),
    # time
    "game_time": frozenset({"game_state.game_time"}),
    "strategy_elapsed": frozenset({"game_state.game_time", "strategy_start_time"}),
    "step_elapsed": frozenset({"game_state.game_time", "step_start_time"}),
    "timer_elapsed": frozenset({"timers", "game_state.game_time"}),
    # events (ADR-0033: derived by runtime/event_source.py from consecutive GameStates)
    # engaged / under_attack are slot-scoped, so they need the group membership too.
    "engaged": frozenset({"groups", "unit_events"}),
    "under_attack": frozenset({"groups", "unit_events"}),
    # ADR-0035: attribution from the driver event stream.
    "damaged_by": frozenset({"groups", "unit_damage_sources"}),
    "event_occurred": frozenset({"events"}),
    "user_cancel": frozenset({"events"}),
}


def atom_data_deps(op: str) -> frozenset[str]:
    """Context fields an atom reads; KeyError for an atom outside the contract."""
    return ATOM_DATA_DEPS[op]


def _distance(a: Point2, b: Point2) -> float:
    return math.hypot(a.x - b.x, a.y - b.y)


@dataclass(slots=True)
class EvaluationContext:
    game_state: GameState
    groups: dict[str, list[str]] = field(default_factory=dict)  # slot -> unit_refs
    params: dict[str, Any] = field(default_factory=dict)
    variables: dict[str, Any] = field(default_factory=dict)
    locals: dict[str, Any] = field(default_factory=dict)
    timers: dict[str, float] = field(default_factory=dict)  # name -> absolute deadline
    events: set[str] = field(default_factory=set)  # strategy-lifetime event names
    unit_events: dict[str, frozenset[str]] = field(default_factory=dict)  # unit_ref -> events
    unit_damage_sources: dict[str, frozenset[str]] = field(default_factory=dict)  # unit_ref -> attacker type_refs
    strategy_start_time: float = 0.0
    step_start_time: float = 0.0
    unit_refs_by_type: dict[str, list[str]] = field(default_factory=dict)
    enemy_unit_positions: list[Point2] = field(default_factory=list)
    tactical: Any = None
    catalog: Any = None
    _town_hall_types: frozenset[str] | None = None

    def unit_refs(self, slot: str, type_ref: str | None = None) -> list[str]:
        refs = self.groups.get(slot, [])
        if type_ref is None:
            return refs
        allowed = set(self.unit_refs_by_type.get(type_ref, []))
        return [r for r in refs if r in allowed]

    def group_center(self, slot: str) -> Point2 | None:
        refs = set(self.groups.get(slot, []))
        if self.tactical is not None:
            units = [u for u in self.game_state.units if u.unit_ref in refs]
            return cast("Point2 | None", self.tactical.group_center(units))
        pts = [u.pos for u in self.game_state.units if u.unit_ref in refs]
        if not pts:
            return None
        return Point2(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))

    def town_hall_type_refs(self) -> frozenset[str]:
        """Town-hall building ids from the catalog (ADR-0002 §2: query by role).

        Returns an empty set when no catalog was supplied; ``has_ready_base`` is then
        undecidable and documented as such in the atom data dependency table.
        """
        if self._town_hall_types is None:
            if self.catalog is None:
                self._town_hall_types = frozenset()
            else:
                self._town_hall_types = frozenset(e.id for e in self.catalog.buildings.where(role="town_hall"))
        return self._town_hall_types

    def slot_has_event(self, slot: str, name: str) -> bool:
        """Whether any current member of ``slot`` carries the unit-level event ``name``.

        This is what makes engaged/under_attack slot-scoped (ADR-0033); they used to accept
        a slot argument and ignore it, so one unit taking damage made every slot true.
        """
        return any(name in self.unit_events.get(ref, frozenset()) for ref in self.groups.get(slot, []))

    def slot_damaged_by(self, slot: str, type_ref: str) -> bool:
        """Whether any member of ``slot`` was recently hit by the given attacker type.

        Attribution comes from the driver event stream (ADR-0035); without it this is always
        false, which is the documented degradation.
        """
        return any(type_ref in self.unit_damage_sources.get(ref, frozenset()) for ref in self.groups.get(slot, []))


def _region_center_or_none(tactical: Any, region: Any) -> Point2 | None:
    """Region center, or None when the region is unknown to the tactical model.

    spec-003 §4.4 keeps ``SpatialIndex.region_center`` strict (it raises for an unknown
    region id); the atom layer is where "no data" becomes None so that no caller ever
    receives a fabricated (0, 0) target.
    """
    try:
        return cast("Point2 | None", tactical.region_center(region))
    except KeyError:
        return None


def eval_predicate(node: Any, ctx: EvaluationContext) -> Any:
    if not isinstance(node, dict):
        return node
    op = node.get("op")
    args = node.get("args", [])
    if op == "const":
        return args[0] if args else node.get("value")
    if op == "param":
        return ctx.params.get(args[0])
    if op == "coalesce":
        # First argument that has data. Lets a strategy declare a fallback target
        # ("visible enemy centroid, otherwise the enemy start location") instead of
        # relying on a fabricated default inside an atom.
        for arg in args:
            value = eval_predicate(arg, ctx)
            if value is not None:
                return value
        return None
    if op == "and":
        return all(eval_predicate(a, ctx) for a in args)
    if op == "or":
        return any(eval_predicate(a, ctx) for a in args)
    if op == "not":
        return not eval_predicate(args[0], ctx)
    if op in ("==", "!=", "<", "<=", ">", ">="):
        left = eval_predicate(args[0], ctx)
        right = eval_predicate(args[1], ctx)
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        if left is None or right is None:
            return False
        if op == "<":
            return left < right
        if op == "<=":
            return left <= right
        if op == ">":
            return left > right
        if op == ">=":
            return left >= right
    if op == "group_count":
        slot = args[0]
        type_ref = args[1] if len(args) > 1 else None
        if type_ref is None:
            return len(ctx.groups.get(slot, []))
        return sum(1 for r in ctx.unit_refs(slot) if r in ctx.unit_refs_by_type.get(type_ref, []))
    if op == "arrived":
        slot = args[0]
        target = eval_predicate(args[1], ctx)
        radius = eval_predicate(args[2], ctx)
        center = ctx.group_center(slot)
        if center is None or target is None or radius is None:
            # 半径常来自参数：没配就当作"没到"，而不是拿 None 去比（006 P1-8）。
            return False
        return _distance(center, target) <= radius
    if op == "distance_between":
        a = ctx.group_center(args[0])
        b = ctx.group_center(args[1])
        if a is None or b is None:
            return False
        return _distance(a, b)
    if op == "group_center_in_region":
        center = ctx.group_center(args[0])
        region = ctx.tactical.regions.get(args[1]) if ctx.tactical else None
        return bool(center and region and region.contains_point(center))
    if op == "group_hp_ratio":
        refs = set(ctx.groups.get(args[0], []))
        units = [u for u in ctx.game_state.units if u.unit_ref in refs]
        if not units:
            return 0.0
        return sum(u.hp_ratio for u in units) / len(units)
    if op == "engaged":
        # Slot-scoped: only this slot's members count (ADR-0033).
        return ctx.slot_has_event(args[0] if args else "", "engaged")
    if op == "under_attack":
        return ctx.slot_has_event(args[0] if args else "", "took_damage")
    if op == "damaged_by":
        # Signature matches the other slot-scoped atoms: damaged_by(slot, type_ref).
        type_ref = eval_predicate(args[1], ctx) if len(args) > 1 else None
        return bool(type_ref) and ctx.slot_damaged_by(args[0] if args else "", str(type_ref))
    if op == "enemy_count_near":
        anchor = eval_predicate(args[0], ctx)
        radius = eval_predicate(args[1], ctx)
        if anchor is None:
            return 0
        return sum(1 for p in ctx.enemy_unit_positions if _distance(anchor, p) <= radius)
    if op == "enemy_visible_in":
        region = args[0] if args else None
        if region is not None and ctx.tactical is not None:
            reg = ctx.tactical.regions.get(region)
            if reg is not None:
                return any(reg.contains_point(p) for p in ctx.enemy_unit_positions)
        return bool(ctx.enemy_unit_positions)
    if op == "has_building":
        type_ref = args[0]
        region = args[1] if len(args) > 1 else None
        ready = eval_predicate(args[2], ctx) if len(args) > 2 else False
        for building in ctx.game_state.buildings:
            if building.type_ref != type_ref:
                continue
            if ready and (building.progress is None or building.progress < 1.0):
                continue
            if region is not None and ctx.tactical is not None:
                reg = ctx.tactical.regions.get(region)
                if (
                    reg is not None
                    and building.placement is not None
                    and building.placement.resolved
                    and building.placement.center is not None
                    and not reg.contains_point(building.placement.center)
                ):
                    continue
            return True
        return False
    if op == "has_ready_base":
        # Own (owner == 0) town hall that has finished building. Town-hall-ness comes
        # from the catalog role, never from a hardcoded type name (ADR-0002 §2).
        town_halls = ctx.town_hall_type_refs()
        if not town_halls:
            return False
        return any(
            building.owner == 0
            and building.type_ref in town_halls
            and (building.progress is None or building.progress >= 1.0)
            for building in ctx.game_state.buildings
        )
    if op == "unit_count":
        type_ref = args[0]
        return sum(1 for u in ctx.game_state.units if u.type_ref == type_ref and u.owner == 0)
    if op == "game_time":
        return ctx.game_state.game_time
    if op == "strategy_elapsed":
        return ctx.game_state.game_time - ctx.strategy_start_time
    if op == "step_elapsed":
        return ctx.game_state.game_time - ctx.step_start_time
    if op == "timer_elapsed":
        name = args[0]
        deadline = ctx.timers.get(name)
        return deadline is not None and ctx.game_state.game_time >= deadline
    if op == "event_occurred":
        return args[0] in ctx.events
    if op == "user_cancel":
        return "user_cancel" in ctx.events
    if op == "group_center":
        return ctx.group_center(args[0])
    if op == "region_center":
        region = eval_predicate(args[0], ctx) if args else None
        if ctx.tactical is None or region is None:
            return None
        return _region_center_or_none(ctx.tactical, region)
    if op == "enemy_center":
        pts = ctx.enemy_unit_positions
        if not pts:
            return None
        return Point2(sum(p.x for p in pts) / len(pts), sum(p.y for p in pts) / len(pts))
    if op == "distance":
        a = eval_predicate(args[0], ctx)
        b = eval_predicate(args[1], ctx)
        if a is None or b is None:
            return False
        return _distance(a, b)
    raise KeyError(f"unknown predicate op {op}")


def apply_action(node: dict, ctx: EvaluationContext) -> dict[str, Any] | None:
    """Apply one action.  Returns an emitted action/exit record, or None.

    State mutations (set_local, set_variable, timers) are applied to ctx.
    """
    op = node.get("op")
    args = node.get("args", [])
    kwargs = node.get("kwargs", {})
    if op == "set_local":
        ctx.locals[args[0]] = eval_predicate(args[1], ctx)
        return None
    if op == "set_variable":
        ctx.variables[args[0]] = eval_predicate(args[1], ctx)
        return None
    if op == "start_timer":
        name = args[0]
        duration = eval_predicate(args[1], ctx)
        ctx.timers[name] = ctx.game_state.game_time + duration
        return None
    if op == "stop_timer":
        ctx.timers.pop(args[0], None)
        return None
    if op == "clear_event":
        # Consume a strategy-level event so event_occurred(name) goes false again; without
        # this, a lifetime-accumulated event would stay true forever (ADR-0033).
        ctx.events.discard(args[0])
        return None
    if op == "exit_step" or op == "exit_strategy":
        return {"type": op, "kind": args[0], "reason": args[1], "payload": kwargs.get("payload")}
    if op == "group_action":
        slot = kwargs.get("slot") or args[0]
        type_ref = kwargs.get("type") or args[1]
        action = kwargs.get("action") or args[2]
        params = kwargs.get("params") or (args[3] if len(args) > 3 else {})
        return {
            "type": "group_action",
            "slot": slot,
            "type_ref": type_ref,
            "action": action,
            "params": params,
        }
    raise KeyError(f"unknown action op {op}")
