"""Flow runtime executor (M6.5).

Drives FlowIR per frame, uses GroupManager for group state and delegates intents
through an IntentSinkPort.  This module depends on flow (allowed) and runtime
ports, never on driver.
"""

from __future__ import annotations

import logging
from typing import Any

from flow.atoms import EvaluationContext, eval_predicate
from flow.executor import FlowExecutor
from flow.ir import FlowIR

from .battle_decisions import battle_parameters
from .group_manager import GroupManager
from .strategy_state import StrategyRuntimeState, structural_param_changes

logger = logging.getLogger(__name__)


class FlowRuntimeExecutor:
    def __init__(self, groups: GroupManager, catalog: Any = None):
        self.groups = groups
        self.catalog = catalog
        self.strategies: dict[str, StrategyRuntimeState] = {}
        self._step_executor = FlowExecutor()
        self._game_time = 0.0

    def attach(
        self,
        strategy_instance_id: str,
        ir: FlowIR,
        group_ids: list[str],
        params: dict[str, Any] | None = None,
    ) -> StrategyRuntimeState:
        if strategy_instance_id in self.strategies:
            raise ValueError(f"strategy instance {strategy_instance_id} already exists")
        for gid in group_ids:
            self.groups.attach_strategy(gid, strategy_instance_id)
        # Ensure FlowIR group_slots know their bound group ids.
        for index, slot in enumerate(ir.group_slots):
            if index < len(group_ids):
                slot["bound_group_id"] = group_ids[index]
        initial_step = next((s for s in ir.steps if s.step_id == ir.initial_step), None)
        state = StrategyRuntimeState(
            strategy_instance_id=strategy_instance_id,
            ir=ir,
            active_step_id=ir.initial_step,
            step_entry_count=1,
            variables={},
            locals=dict(initial_step.locals) if initial_step is not None else {},
        )
        self.strategies[strategy_instance_id] = state
        return state

    def reload_strategy(
        self,
        strategy_instance_id: str,
        ir: FlowIR,
        group_ids: list[str],
    ) -> StrategyRuntimeState:
        """Reload an existing strategy in place when its strategy id is unchanged.

        Preserves active step, step counters, variables and locals where possible;
        falls back to a full re-attach for genuinely different strategies.
        """
        state = self.strategies.get(strategy_instance_id)
        if state is None:
            return self.attach(strategy_instance_id, ir, group_ids)

        # A FAILED/DONE instance is finished for good.  Reloading it under the same id means
        # the player asked to run it again ("前压" after the army died), so restart from the
        # initial step instead of preserving a terminal state forever.
        if state.status in {"FAILED", "DONE"}:
            for gid, group_state in list(self.groups.groups.items()):
                if group_state.bound_strategy_instance_id == strategy_instance_id:
                    self.groups.detach_strategy(gid)
            del self.strategies[strategy_instance_id]
            return self.attach(strategy_instance_id, ir, group_ids)

        # A different strategy, or a structural parameter change, is not a reload - it is a
        # different thing wearing the same instance id, and keeping the old step progress
        # would mean running the new plan from the middle of the old one (ADR-0013).
        structural = structural_param_changes(state.ir, ir)
        if state.ir.source.get("strategy_id") != ir.source.get("strategy_id") or structural:
            for gid in list(self.groups.groups):
                if self.groups.groups[gid].bound_strategy_instance_id == strategy_instance_id:
                    self.groups.detach_strategy(gid)
            del self.strategies[strategy_instance_id]
            return self.attach(strategy_instance_id, ir, group_ids)

        old_bound: set[str] = set()
        for slot in state.ir.group_slots:
            bound_gid = slot.get("bound_group_id")
            if bound_gid:
                old_bound.add(str(bound_gid))
        new_bound = set(group_ids)
        for gid in old_bound - new_bound:
            if gid in self.groups.groups and self.groups.groups[gid].bound_strategy_instance_id == strategy_instance_id:
                self.groups.detach_strategy(gid)
        for gid in new_bound - old_bound:
            if gid in self.groups.groups:
                self.groups.attach_strategy(gid, strategy_instance_id)

        state.ir = ir
        for index, slot in enumerate(ir.group_slots):
            if index < len(group_ids):
                slot["bound_group_id"] = group_ids[index]
        step_ids = {s.step_id for s in ir.steps}
        if state.active_step_id not in step_ids:
            state.active_step_id = ir.initial_step
            state.step_entry_count = 1
            state.step_start_time = None
        state.last_action_keys.clear()
        state.last_group_refs = ()
        # A reloaded strategy starts a new life: its event stream must not carry over
        # (ADR-0033 scopes event_occurred to the current Strategy life).
        state.observed_events.clear()
        return state

    def signal_event(self, name: str, instance_id: str | None = None) -> int:
        """Inject a strategy-level event (e.g. user_cancel); returns how many got it.

        ``user_cancel`` is a user intent, not a game observation, so it enters here instead
        of through the state diff (ADR-0033).
        """
        targets = [self.strategies[instance_id]] if instance_id in self.strategies else []
        if instance_id is None:
            targets = [s for s in self.strategies.values() if s.status == "RUNNING"]
        for state in targets:
            state.observed_events.add(name)
        return len(targets)

    def step(self, game_state: Any, tactical: Any = None, events: Any = None) -> list[dict[str, Any]]:
        """Evaluate all running strategies for one frame; return emitted actions.

        ``tactical`` is the optional spatial model (regions + spatial tools) used by
        region/group atoms.  It stays optional so offline fixtures keep working; when it
        is absent, region atoms evaluate to None instead of a fabricated (0, 0).

        ``events`` is an optional :class:`runtime.event_source.EventSnapshot`.  Its frame
        events accumulate into each running strategy (strategy-lifetime scope) and its
        unit-level view answers the slot-scoped engaged/under_attack atoms (ADR-0033).
        Without it, event atoms stay false - the documented pre-event-source behaviour.
        """
        self._game_time = game_state.game_time
        frame_events = frozenset(getattr(events, "frame_events", ()) or ()) if events is not None else frozenset()
        unit_events: dict[str, frozenset[str]] = (
            dict(getattr(events, "unit_events", {}) or {}) if events is not None else {}
        )
        damage_sources: dict[str, frozenset[str]] = (
            dict(getattr(events, "unit_damage_sources", {}) or {}) if events is not None else {}
        )
        emitted: list[dict[str, Any]] = []
        for state in list(self.strategies.values()):
            if state.status != "RUNNING":
                continue
            try:
                emitted.extend(self._step_one(state, game_state, tactical, frame_events, unit_events, damage_sources))
            except Exception as exc:  # noqa: BLE001 - one broken strategy must not freeze the others
                self._fail_strategy(state, exc)
        return emitted

    def _step_one(
        self,
        state: StrategyRuntimeState,
        game_state: Any,
        tactical: Any,
        frame_events: frozenset[str],
        unit_events: dict[str, frozenset[str]],
        damage_sources: dict[str, frozenset[str]],
    ) -> list[dict[str, Any]]:
        """Evaluate one running strategy and return its actions (may raise; caller isolates)."""
        actions: list[dict[str, Any]] = []
        # If group membership changed, clear dedup so commands are resent.
        current_refs = self._group_refs(state)
        if current_refs != state.last_group_refs:
            state.last_action_keys.clear()
        if state.strategy_start_time is None:
            state.strategy_start_time = game_state.game_time
        if state.step_start_time is None:
            state.step_start_time = game_state.game_time
        state.observed_events |= frame_events
        ctx = self._build_context(state, game_state, tactical, unit_events, damage_sources)
        result = self._step_executor.evaluate(state.ir, state.active_step_id, ctx)
        if result.exit_event is not None:
            if result.exit_event["type"] == "exit_step":
                self._route_exit_step(state, result.exit_event)
            else:
                self._finish_strategy(state, result.exit_event)
        for action in result.actions:
            resolved = dict(action)
            if isinstance(resolved.get("type_ref"), dict) and "op" in resolved["type_ref"]:
                resolved["type_ref"] = eval_predicate(resolved["type_ref"], ctx)
            if isinstance(resolved.get("params"), dict):
                resolved["params"] = {
                    k: (eval_predicate(v, ctx) if isinstance(v, dict) and "op" in v else v)
                    for k, v in resolved["params"].items()
                }
            # Attribute the action to its strategy instance: with more than one instance
            # the pipeline otherwise resolves every slot against the first IR and sends
            # instance #2's orders to instance #1's group (B5).
            resolved["instance_id"] = state.strategy_instance_id
            key = self._action_key(state, resolved)
            if key in state.last_action_keys:
                continue
            state.last_action_keys.add(key)
            actions.append(resolved)
        state.last_group_refs = current_refs
        return actions

    def _fail_strategy(self, state: StrategyRuntimeState, exc: Exception) -> None:
        """Mark a strategy FAILED instead of aborting the whole frame (B8)."""
        logger.exception("strategy %s failed; marking FAILED", state.strategy_instance_id)
        state.last_action_keys.clear()
        state.status = "FAILED"
        reason = f"{type(exc).__name__}: {exc}"
        state.last_exit = {
            "type": "exit_strategy",
            "kind": "failed",
            "reason": "RUNTIME_ERROR",
            "payload": {"error": reason},
        }

    def pause_strategy(self, strategy_instance_id: str) -> bool:
        state = self.strategies.get(strategy_instance_id)
        if state is None or state.status != "RUNNING":
            return False
        state.status = "PAUSED"
        for gid in self.groups.groups:
            if self.groups.groups[gid].bound_strategy_instance_id == strategy_instance_id:
                self.groups.pause(gid)
        return True

    def resume_strategy(self, strategy_instance_id: str) -> bool:
        state = self.strategies.get(strategy_instance_id)
        if state is None or state.status != "PAUSED":
            return False
        state.status = "RUNNING"
        for gid in self.groups.groups:
            if self.groups.groups[gid].bound_strategy_instance_id == strategy_instance_id:
                self.groups.resume(gid)
        return True

    def _build_context(
        self,
        state: StrategyRuntimeState,
        game_state: Any,
        tactical: Any = None,
        unit_events: dict[str, frozenset[str]] | None = None,
        unit_damage_sources: dict[str, frozenset[str]] | None = None,
    ) -> EvaluationContext:
        groups: dict[str, list[str]] = {}
        for slot in state.ir.group_slots:
            gid = slot.get("bound_group_id")
            if gid and gid in self.groups.groups:
                groups[slot["name"]] = list(self.groups.groups[gid].leased_units)
        unit_refs_by_type: dict[str, list[str]] = {}
        for u in game_state.units:
            unit_refs_by_type.setdefault(u.type_ref, []).append(u.unit_ref)
        # owner 0 is us, -1 is neutral (e.g. vespene geysers pushed by the driver);
        # everything else is hostile.  Keeping neutrals out matters because the enemy
        # center atom would otherwise be dragged towards map resources.
        enemy_unit_positions = [u.pos for u in game_state.units if u.owner not in (0, -1)]
        ctx = EvaluationContext(
            game_state=game_state,
            groups=groups,
            params=state.ir.params,
            variables=state.variables,
            locals=state.locals,
            timers=state.timers,
            events=state.observed_events,
            unit_events=unit_events or {},
            unit_damage_sources=unit_damage_sources or {},
            unit_refs_by_type=unit_refs_by_type,
            enemy_unit_positions=enemy_unit_positions,
            tactical=tactical,
            catalog=self.catalog,
            # 0.0 is a real start time (a strategy can start at game second 0): fall back only
            # when the timestamp is genuinely uninitialised (None), never with ``or``.
            strategy_start_time=(
                state.strategy_start_time if state.strategy_start_time is not None else game_state.game_time
            ),
            step_start_time=state.step_start_time if state.step_start_time is not None else game_state.game_time,
        )
        ctx.params = battle_parameters(state, ctx)
        return ctx

    def _route_exit_step(self, state: StrategyRuntimeState, exit_event: dict[str, Any]) -> None:
        edge = next(
            (
                e
                for e in state.ir.edges
                if e["from"] == state.active_step_id
                and e["kind"] == exit_event["kind"]
                and e["reason"] == exit_event["reason"]
            ),
            None,
        )
        if edge is None:
            self._finish_strategy(
                state,
                {"type": "exit_strategy", "kind": "failed", "reason": "INVALID_TARGET", "payload": None},
            )
            return
        # Loop limits.
        max_transitions = state.ir.loop_limits.get("max_step_transitions", 100)
        if state.step_transition_count >= max_transitions:
            self._finish_strategy(
                state, {"type": "exit_strategy", "kind": "failed", "reason": "LOOP_LIMIT", "payload": None}
            )
            return
        edge_key = (edge["from"], edge["kind"], edge["reason"])
        state.edge_iterations[edge_key] = state.edge_iterations.get(edge_key, 0) + 1
        if edge.get("max_iterations") is not None and state.edge_iterations[edge_key] > edge["max_iterations"]:
            self._finish_strategy(
                state, {"type": "exit_strategy", "kind": "failed", "reason": "LOOP_LIMIT", "payload": None}
            )
            return
        state.active_step_id = edge["to"]
        state.step_transition_count += 1
        state.step_entry_count += 1
        state.last_action_keys.clear()
        state.step_start_time = self._game_time
        next_step = next((s for s in state.ir.steps if s.step_id == state.active_step_id), None)
        state.locals = dict(next_step.locals) if next_step is not None else {}

    def _finish_strategy(self, state: StrategyRuntimeState, exit_event: dict[str, Any]) -> None:
        state.status = "DONE" if exit_event["kind"] == "done" else "FAILED"
        state.last_exit = exit_event
        for gid in self.groups.groups:
            gs = self.groups.groups[gid]
            if gs.bound_strategy_instance_id == state.strategy_instance_id:
                if state.ir.on_exit == "release":
                    self.groups.release(gid)
                else:
                    self.groups.detach_strategy(gid)

    def _group_refs(self, state: StrategyRuntimeState) -> tuple[str, ...]:
        refs: list[str] = []
        for slot in state.ir.group_slots:
            gid = slot.get("bound_group_id")
            if gid and gid in self.groups.groups:
                refs.extend(sorted(self.groups.groups[gid].leased_units))
        return tuple(refs)

    def _action_key(self, state: StrategyRuntimeState, action: dict[str, Any]) -> str:
        slot = action.get("slot", "")
        type_ref = action.get("type_ref", "")
        act = action.get("action", "")
        params = action.get("params", {})
        return f"{state.strategy_instance_id}:{state.active_step_id}:{slot}:{type_ref}:{act}:{sorted(params.items())}"
