"""LivePipeline: the single application orchestrator for the supported main path.

This replaces the former run.py callback soup with a testable class.
"""

from __future__ import annotations

import functools
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Concatenate

from core.commands import CommandService
from core.execution_receipts import observe
from core.group_binding import GroupBinder
from core.live_config import LivePipelineConfig
from core.macro_queue import MacroQueue
from core.player_control import PlayerControl
from core.projection import compute_projection
from core.serialization import flow_payload, history_payload
from core.strategy_admin import StrategyAdmin
from core.strategy_policy import strategy_macro
from flow.editor import FlowEditor
from flow.schemas import FlowAssembly, StrategyInstanceSpec, StrategySpec
from game import GameCatalog, GameState, Point2
from game.events import Intent
from game.ports import GamePort
from mechanics import get_mechanics
from mechanics.base import LayerComputer
from runtime.action_intent import action_to_intent
from runtime.event_source import EVENT_UNIT_TAKEN_OVER, EVENT_USER_CANCEL, EventTracker
from runtime.executor import FlowRuntimeExecutor
from runtime.field_ops import field_intents
from runtime.fire_control import coordinate
from runtime.flow_reload import FlowReloader
from runtime.group_manager import GroupManager
from runtime.live_tactical import build_live_map_model, cluster_payload, region_center_or_none
from runtime.macro import (
    MacroConfig,
    plan_macro,
)
from runtime.orders import (
    TrainingPlan,
    UnitOrderPlan,
)
from runtime.permit_view import PermitView
from runtime.reinforcements import reinforcement_intents
from runtime.takeover import TakeoverLedger, apply_takeovers
from runtime.unit_pool import UnitPool
from runtime.user_takeover import UserTakeoverDetector
from tactical_map import MapModel, SpatialIndex
from view.state_payload import assemble_state_payload, raw_state_to_payload

logger = logging.getLogger(__name__)


def _synchronized[**P, R](
    method: Callable[Concatenate[LivePipeline, P], R],
) -> Callable[Concatenate[LivePipeline, P], R]:
    """Serialize a pipeline entry point against the game thread's frame processing.

    The API/browser threads and the SC2 game thread mutate the same GroupManager,
    UnitPool, FlowEditor and executor state.  One re-entrant lock around every entry point
    is the coarse but correct V1 answer; routing commands through a queue consumed by the
    game thread is the follow-up design (see ADR-0031).
    """

    @functools.wraps(method)
    def wrapper(self: LivePipeline, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._mutex:
            return method(self, *args, **kwargs)

    return wrapper


@dataclass(slots=True)
class LivePipeline:
    """组合层：把 driver 接上各引擎层，供 run.py 与 service 模式使用。"""

    config: LivePipelineConfig
    directive_permit: PermitView | None = field(default=None, init=False, repr=False)
    catalog: GameCatalog = field(default_factory=GameCatalog.load_all)
    layer_computer: LayerComputer | None = None
    pool: UnitPool | None = None
    groups: GroupManager | None = None
    executor: FlowRuntimeExecutor | None = None
    editor: FlowEditor | None = None
    takeover_detector: UserTakeoverDetector = field(default_factory=UserTakeoverDetector)
    on_intents_submitted: Callable[[list[Any]], None] | None = None

    # State
    latest_state: dict[str, Any] | None = None
    latest_flow: dict[str, Any] = field(default_factory=lambda: {"strategies": [], "groups": []})
    latest_projection: dict[str, Any] | None = None
    history: dict[str, list] = field(
        default_factory=lambda: {"minerals": [], "vespene": [], "supply_used": [], "supply_cap": []}
    )
    port: GamePort | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    # Guards every mutation of pipeline state. Re-entrant because the public command
    # methods call each other (build_production_now -> build_supply_now).
    _mutex: threading.RLock = field(default_factory=threading.RLock)
    _last_projection_time: float | None = None
    _last_assembly_json: str = ""
    _last_macro_time: float | None = None
    _last_enriched: GameState | None = None
    _map_model: MapModel | None = None
    _tactical: SpatialIndex | None = None
    # Derives game events from consecutive frames (ADR-0033); one per game.
    _event_tracker: EventTracker = field(default_factory=EventTracker)
    _latest_events: Any = None
    _ir: Any = None
    _commands: Any = None
    control: PlayerControl = field(init=False)
    before_actions: Callable[[], None] | None = None
    _admin: Any = None
    _macro_queue: MacroQueue = field(default_factory=MacroQueue)
    _takeover: TakeoverLedger = field(default_factory=TakeoverLedger)
    # Owns create/recreate/refill of the group a strategy instance is bound to (B3/B4).
    _binder: Any = None
    # Flow reload retry state (B4): a failed reload must be retried, not remembered as done.
    _next_reload_attempt: float = 0.0
    _flow_reload_error: str | None = None

    def __post_init__(self) -> None:
        self.layer_computer = LayerComputer(self.catalog)
        self.pool = UnitPool()
        self.groups = GroupManager(self.pool)
        self.executor = FlowRuntimeExecutor(self.groups, catalog=self.catalog)
        self.control = PlayerControl(self)
        self._commands = CommandService(self, self.control)
        self._admin = StrategyAdmin(self)
        self._setup_editor()

    def _setup_editor(self) -> None:
        strategy_instances: list[StrategyInstanceSpec] = []
        if self.config.strategy_ref:
            strategy_instances.append(
                StrategyInstanceSpec(
                    instance_id=self.config.strategy_instance_id,
                    strategy_ref=self.config.strategy_ref,
                    bindings={"main": self.config.group_id},
                    params={
                        "min_marines": self.config.min_marines,
                        "min_medivacs": self.config.min_medivacs,
                        "target_region": self.config.target_region,
                        "hold_region": self.config.hold_region,
                        "unit_type": self.config.group_type_ref,
                    },
                )
            )
        assembly = FlowAssembly(
            id="live",
            race=self.config.race,
            groups=[],
            strategy_instances=strategy_instances,
        )
        self.editor = FlowEditor(
            assembly, self.catalog, get_mechanics(self.config.race), strategies=self._admin.all_strategies()
        )
        # Startup compiles through the same gate as patches/reloads: compiling here with a
        # bare FlowCompiler let a strategy that the gate would reject (dynamic type_ref)
        # reach the executor by a path the submission gate never saw (B8).
        new_irs = self.editor.gate.compile(assembly)
        self._ir = new_irs[0] if new_irs else None
        assert self.groups is not None and self.pool is not None
        self._binder = GroupBinder(
            config=self.config,
            groups=self.groups,
            pool=self.pool,
            editor=self.editor,
            anchor=lambda: self._group_anchor(self._last_enriched),
        )

        self._last_assembly_json = assembly.model_dump_json()

    def _signal_user_cancel(self, instance_id: str) -> None:
        """An explicit cancellation stops the whole strategy."""
        if self.executor is not None:
            self.executor.signal_event(EVENT_USER_CANCEL, instance_id)

    def _signal_unit_takeover(self, instance_id: str) -> None:
        """Hand off the affected units while the remaining group keeps running."""
        if self.executor is not None:
            self.executor.signal_event(EVENT_UNIT_TAKEN_OVER, instance_id)

    def _ensure_group_and_strategy(self, state: GameState) -> None:
        assert self.executor is not None
        # Do not touch workers at startup: only create a bound group when a
        # strategy is actually active, so all SCVs keep mining normally.
        if self._ir is None or self._binder is None:
            return
        self._binder.ensure_main(self.executor, self._ir, self.config.strategy_instance_id)

    # Merge distance for the cockpit's cluster overlay, in world units. Roughly a small
    # engagement's worth of spread: large enough that a moving army stays one blob, small
    # enough that two separate pushes do not merge into a fictitious third one.
    CLUSTER_RADIUS = 6.0

    def _ensure_tactical(self, enriched: GameState) -> None:
        """Build the live spatial model once per game, then rebind it every frame.

        Map geometry is captured by the driver on iteration 0, so it is already available
        on the first frame.  The model needs our own units to decide which start location
        is the main base, so building is deferred until at least one own unit is visible.
        Until then region atoms simply have no data (and therefore produce no commands),
        which is the intended safe degradation.
        """
        if self.port is None:
            return
        if self._map_model is None:
            if not any(u.owner == 0 for u in enriched.units):
                return
            self._map_model = build_live_map_model(self.port.map_geometry, enriched)
            if self._map_model is None:
                return
            self._tactical = SpatialIndex(enriched, self._map_model, self.catalog)
            return
        if self._tactical is not None:
            self._tactical.rebind(enriched)

    def _group_anchor(self, state: GameState | None) -> Point2:
        """Anchor for group selection: own base center, else own centroid, else origin."""
        center = region_center_or_none(self._tactical, "main_base")
        if center is not None:
            return center
        own = [u.pos for u in state.units if u.owner == 0] if state is not None else []
        if own:
            return Point2(sum(p.x for p in own) / len(own), sum(p.y for p in own) / len(own))
        return Point2(0, 0)

    def _reload_flow(self) -> None:
        assert self.editor is not None and self.groups is not None and self.executor is not None
        assert self._binder is not None
        reloader = FlowReloader(
            groups=self.groups,
            executor=self.executor,
            compile_assembly=self.editor.gate.compile,
            ensure_group=self._binder.ensure,
        )
        new_irs = reloader.reload(self.editor.assembly)
        self._ir = new_irs[0] if new_irs else None

    def on_raw_state(self, raw: Any) -> dict[str, Any]:
        """Process one RawGameState frame. Returns the serialized state payload.

        Runs on the game thread and holds ``_mutex`` for the whole frame, so an API command
        can never mutate groups/pool/flow halfway through an evaluation.
        """
        with self._mutex:
            return self._on_raw_state_locked(raw)

    def _on_raw_state_locked(self, raw: Any) -> dict[str, Any]:
        assert self.layer_computer is not None and self.pool is not None and self.groups is not None
        assert self.executor is not None and self.editor is not None

        player = raw.players.get(0)
        if player is not None:
            # Published to the API thread under the same lock as latest_state (006 P1-1).
            with self._lock:
                self.history["minerals"].append((raw.game_time, player.minerals))
                self.history["vespene"].append((raw.game_time, player.vespene))
                self.history["supply_used"].append((raw.game_time, player.supply_used))
                self.history["supply_cap"].append((raw.game_time, player.supply_cap))

        layers = self.layer_computer.compute(raw.buildings or (), raw.map_layers)
        enriched = GameState.from_raw(raw, map_layers=layers)
        self._last_enriched = enriched
        # Derive game events BEFORE the pool sync drops dead units, so unit_lost is visible
        # (ADR-0033), and before the executor step that consumes them. Driver callbacks
        # (ADR-0035) contribute exact amounts, enemy deaths and attacker attribution.
        driver_events = (
            self.port.consume_events() if self.port is not None and hasattr(self.port, "consume_events") else []
        )
        self._latest_events = self._event_tracker.observe(enriched, driver_events)
        self.pool.sync_from_state(enriched.units)
        self.takeover_detector.retain(self.pool.known_refs())
        # Refresh cached group views from the pool before anything reads group_count:
        # dead units were counted forever and GROUP_EMPTY never fired (B3).
        self.groups.refresh_views()
        self._takeover.prune(self.pool.known_refs())

        apply_takeovers(
            units=enriched.units,
            detector=self.takeover_detector,
            groups=self.groups,
            pool=self.pool,
            ledger=self._takeover,
            game_time=enriched.game_time,
            # Ownership is per unit; only an explicit cancellation stops the strategy.
            on_group_taken=self._signal_unit_takeover,
            enemy_buildings=enriched.buildings,
        )

        if self.pool and self.groups:
            self._takeover.maybe_reengage(
                enriched,
                user_leased_refs=self.pool.user_leased,
                groups=self.groups,
                reengage_after_seconds=self.config.reengage_after_seconds,
                pool=self.pool,
            )
        if self.control.receipts is not None:
            observe(self, "frame", driver_events)
        self._maybe_recompute_projection(enriched)
        self._ensure_tactical(enriched)
        try:
            self._ensure_group_and_strategy(enriched)
        except Exception as exc:  # a released/bound group must never crash the frame
            logger.exception("group/strategy ensure failed: %s", exc)
            self._flow_reload_error = f"{type(exc).__name__}: {exc}"

        self.control.forecast = self.control.forecaster.observe(enriched)
        if self.before_actions is not None:
            self.before_actions()
        self.control.runner.tick()
        self.control.check_posture()
        current_json = self.editor.assembly.model_dump_json()
        if current_json != self._last_assembly_json and enriched.game_time >= self._next_reload_attempt:
            try:
                self._reload_flow()
            except Exception as exc:  # never let a bad tactic kill the game, but retry
                self._flow_reload_error = f"{type(exc).__name__}: {exc}"
                self._next_reload_attempt = enriched.game_time + 2.0
                logger.warning("flow reload failed, keeping previous flow (retry in 2s): %s", exc)
            else:
                self._last_assembly_json = current_json
                self._next_reload_attempt = 0.0
                self._flow_reload_error = None

        try:
            actions = self.executor.step(enriched, tactical=self._tactical, events=self._latest_events)
        except Exception as exc:  # never let a bad tactic kill the game
            logger.exception("executor step failed, no actions this frame: %s", exc)
            actions = []
        self._submit_actions(actions, enriched)
        if not self.control.production_busy():
            self._try_pending_macro()
        if not self.control.production_busy():
            self._maybe_run_macro(enriched)
        # 执行器/兵权组/本帧事件 -> 驾驶舱 flow payload。纯转换在 core/serialization.py，
        # 这里只负责把现场状态交出去。
        flow = flow_payload(self.executor, self.groups, self._latest_events, actions)
        # 组装属于只读视图层（view.state_payload）：这里只提供素材。
        derived = {layer_id: layers.get(layer_id) for layer_id in ("power", "addon_attachment")}
        result = self.port.last_result if self.port is not None else None
        payload = assemble_state_payload(
            raw_state_to_payload(raw),
            flow,
            cluster_payload(self._tactical, self.catalog, self.CLUSTER_RADIUS),
            result,
            derived_layers={k: v for k, v in derived.items() if v is not None},
        )
        payload.update(self.control.telemetry())
        self.control.attach_receipts(payload)
        if self.control.directives is not None:
            self.control.directives.publish(
                self, payload, frame=True, ended=result is not None, driver_events=driver_events
            )
        with self._lock:
            self.latest_state = payload
            self.latest_flow = flow
        return payload

    def _maybe_run_macro(self, enriched: GameState) -> None:
        if not self.config.macro_enabled or self.port is None:
            return
        if (
            self._last_macro_time is not None
            and enriched.game_time - self._last_macro_time < self.config.macro_interval
        ):
            return
        support_target = self.config.min_medivacs if self.config.race == "terran" else 2
        unavailable = frozenset(self.pool.user_leased) if self.pool is not None else frozenset()
        intents = plan_macro(
            enriched,
            self.catalog,
            strategy_macro(
                MacroConfig(
                    enabled=True,
                    race=self.config.race,
                    worker_target=self.config.worker_target,
                    army_target=self.config.min_marines,
                    support_army_target=support_target,
                    unavailable_unit_refs=unavailable,
                    recent_addon_hosts=self.control.recent_addon_hosts(enriched.game_time),
                ),
                self._ir.source.get("strategy_id") if self._ir else None,
                enriched,
                self.executor.strategies.get(self.config.strategy_instance_id) if self.executor else None,
                forecast=self.control.forecast,
            ),
        )
        if intents:
            self.control.paid_frame = enriched
            for intent in intents:
                self.takeover_detector.register_intent(intent, catalog=self.catalog)
            self.port.submit_intents(intents)
            observe(self, "submitted", "automatic", intents)
            self.control.record_macro(intents, enriched.game_time)
            if self.on_intents_submitted is not None:
                self.on_intents_submitted(intents)
            self._last_macro_time = enriched.game_time

    def _maybe_recompute_projection(self, enriched: GameState) -> None:
        if (
            self._last_projection_time is not None
            and enriched.game_time - self._last_projection_time < self.config.projection_interval
        ):
            return
        try:
            payload = compute_projection(enriched, self.catalog, self.config)
            with self._lock:
                self.latest_projection = payload
            self._last_projection_time = enriched.game_time
        except Exception:
            # A projection that fails every frame used to leave the cockpit blank with
            # nobody able to tell why. Never fatal, but never silent either.
            logger.warning("projection publish failed; cockpit keeps the previous curve", exc_info=True)

    def _submit_actions(self, actions: list[dict[str, Any]], enriched: GameState) -> None:
        if self.port is None:
            return
        assert self.groups is not None and self.pool is not None and self.executor is not None
        home = region_center_or_none(self._tactical, "main_base")
        intents = field_intents(self.executor, enriched, home, self._tactical, self._latest_events)
        for action in actions:
            unit_refs = self.control.action_units(action)
            intent = action_to_intent(action, unit_refs, seq=enriched.seq, game_time=enriched.game_time)
            if intent is not None:
                intents.append(intent)
        intents += reinforcement_intents(self.executor, enriched, home, self._latest_events)
        intents = coordinate(self, enriched, intents)
        if self.directive_permit is not None:
            intents = self.directive_permit.filter(self, enriched, intents)
        observe(self, "decision")
        if intents:
            for intent in intents:
                self.takeover_detector.register_intent(intent, catalog=self.catalog)
            self.port.submit_intents(intents)
            observe(self, "submitted", "tactical", intents)
            if self.on_intents_submitted is not None:
                self.on_intents_submitted(intents)

    @_synchronized
    def record_directive(self, change: dict[str, Any]) -> dict[str, Any]:
        """Trusted, in-process shadow input only. Never registered as an HTTP or game command."""
        if self.control.directives is None:
            return {"ok": False, "error": "disabled"}
        return self.control.directives.publish(self, change=change) or {"ok": False, "error": "no_event"}

    @_synchronized
    def runtime_handler(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._commands.runtime_handler(payload)

    def _dispatch_macro(self, command: Any, payload: dict[str, Any], count: int) -> dict[str, Any]:
        return self._commands._dispatch_macro(command, payload, count)

    @_synchronized
    def submit_direct_command(
        self,
        unit_refs: list[str],
        action: str,
        target: Point2,
    ) -> dict[str, Any]:
        """Submit a direct user command (map click / selected units) to SC2."""
        if self.port is None:
            return {"ok": False, "error": "对局没在运行"}
        if not unit_refs:
            return {"ok": False, "error": "没有选中任何单位"}
        intent = Intent(
            kind=action,
            type_ref=None,
            target=target,
            unit_refs=tuple(unit_refs),
            params={},
            reason="user",
        )
        from core.user_orders import submit_user_order

        submit_user_order(self, intent)
        return {"ok": True, "intents": 1, "units": len(unit_refs), "action": action}

    @_synchronized
    def set_macro_enabled(self, enabled: bool) -> dict[str, Any]:
        self.config.macro_enabled = enabled
        return {"ok": True, "enabled": enabled}

    def macro_status(self) -> dict[str, Any]:
        return {"enabled": self.config.macro_enabled, "interval": self.config.macro_interval}

    @_synchronized
    def expand_now(self) -> dict[str, Any]:
        return self._commands.expand_now()

    @_synchronized
    def build_production_now(self, count: int = 1) -> dict[str, Any]:
        return self._commands.build_production_now(count)

    @_synchronized
    def build_supply_now(self) -> dict[str, Any]:
        return self._commands.build_supply_now()

    @_synchronized
    def build_air_production_now(self) -> dict[str, Any]:
        return self._commands.build_air_production_now()

    @_synchronized
    def train_unit_now(self, type_ref: str, count: int = 1) -> dict[str, Any]:
        return self._commands.train_unit_now(type_ref, count)

    @_synchronized
    def build_structure_now(self, type_ref: str, count: int = 1) -> dict[str, Any]:
        return self._commands.build_structure_now(type_ref, count)

    def _morph_from_mother(self, plan: TrainingPlan) -> dict[str, Any]:
        return self._commands._morph_from_mother(plan)

    def _start_prerequisite(self, ref: str) -> dict[str, Any]:
        return self._commands._start_prerequisite(ref)

    @_synchronized
    def attack_move_now(self) -> dict[str, Any]:
        return self._commands.attack_move_now()

    @_synchronized
    def scout_now(self) -> dict[str, Any]:
        return self._commands.scout_now()

    def _submit_user_order(self, kind: str, plan: UnitOrderPlan) -> dict[str, Any]:
        return self._commands._submit_user_order(kind, plan)

    @_synchronized
    def move_group_now(self, single: bool = False) -> dict[str, Any]:
        return self._commands.move_group_now(single)

    @_synchronized
    def research_now(self) -> dict[str, Any]:
        return self._commands.research_now()

    @_synchronized
    def cancel_production(self, unit_refs: list[str] | None = None) -> dict[str, Any]:
        return self._commands.cancel_production(unit_refs)

    def _submit_macro_intents(self, intents: list[Intent]) -> None:
        return self._commands._submit_macro_intents(intents)

    def _enqueue_macro(self, payload: dict[str, Any]) -> None:
        return self._commands._enqueue_macro(payload)

    def _try_pending_macro(self) -> None:
        return self._commands._try_pending_macro()

    @_synchronized
    def register_strategy(self, spec: StrategySpec) -> dict[str, Any]:
        return self._admin.register_strategy(spec)

    @_synchronized
    def apply_strategy(
        self,
        spec: StrategySpec,
        instance_id: str | None = None,
        group_id: str | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        result = self._admin.apply_strategy(spec, instance_id, group_id, params)
        self.control.revision += int(result["ok"])
        return result

    @_synchronized
    def apply_patch(self, patch: dict[str, Any]) -> Any:
        result = self._admin.apply_patch(patch)
        self.control.revision += int(result.ok)
        return result

    @_synchronized
    def list_custom_strategies(self) -> list[dict[str, Any]]:
        return self._admin.list_custom_strategies()

    def map_geometry_provider(self) -> dict[str, Any] | None:
        if self.port is None:
            return None
        return self.port.map_geometry

    def apply_errors_provider(self) -> list[dict[str, Any]]:
        """Intents the game could not execute, plus assembly-reload failures (B4).

        The reload error is why the cockpit's "策略已切换" could be a lie; surface it through
        the same health channel instead of only in the log.
        """
        errors = list(getattr(self.port, "last_apply_errors", [])) if self.port is not None else []
        if self._flow_reload_error:
            errors.append({"kind": "flow_reload", "reason": self._flow_reload_error})
        return errors

    def result_provider(self) -> str | None:
        """The match verdict, if one has landed. /api/health carries it so a player-facing
        client can stop polling the moment the game ends, instead of idling until a timeout."""
        if self.port is None:
            return None
        return getattr(self.port, "last_result", None)

    # Provider hooks for the API.
    def state_provider(self) -> dict[str, Any] | None:
        with self._lock:
            return self.latest_state

    def flow_provider(self) -> dict[str, Any]:
        with self._lock:
            return self.latest_flow

    def history_provider(self) -> dict[str, list]:
        with self._lock:
            return history_payload(self.history)

    def projection_provider(self) -> dict[str, Any] | None:
        with self._lock:
            return self.latest_projection
