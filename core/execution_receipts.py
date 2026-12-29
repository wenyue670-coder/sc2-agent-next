"""P0 evidence only. No model, IO, action, port polling, retry or permission decisions."""

from __future__ import annotations

from collections import Counter, OrderedDict, deque
from copy import deepcopy
from itertools import islice
from typing import Any

from game import Point2
from runtime.march_orders import matches


def observe(pipeline: Any, method: str, *args: Any) -> None:
    """Fail open for the existing controller. Stop only the diagnostic on a fault."""
    log = getattr(getattr(pipeline, "control", None), "receipts", None)
    if not isinstance(log, ExecutionReceipts):
        return
    if not log.fault:
        try:
            getattr(log, method)(pipeline, *args)
        except Exception as exc:
            log.fault = type(exc).__name__
    if log.fault and method == "attach":
        args[0]["execution_receipts"] = {"fault": log.fault, "disabled": True}


class ExecutionReceipts:
    """Bounded single-writer observer under the pipeline lock. Sequence numbers are local to a session."""

    def __init__(self, capacity: int = 256) -> None:
        self.epoch = 0
        self._reset(capacity)

    def _reset(self, capacity: int) -> None:
        """Discard per-game evidence without reinitializing the observer itself."""
        self.events: deque[dict[str, Any]] = deque(maxlen=capacity)
        self.totals: Counter[str] = Counter()
        self.ids: OrderedDict[str, int | None] = OrderedDict()
        self.tracking: dict[str, tuple[int, str, Point2, float, bool]] = {}
        self.session: str | None = None
        self.stamp = (-1, -1.0)
        self.serial = 0
        self.error_seq = 0
        self.unknown_errors = False
        self.last_event = -1
        self.last_mission: Any = None
        self.last_decision: Any = None

        self.fault: str | None = None

    def snapshot(self, limit: int = 8) -> dict[str, Any]:
        recent = list(islice(reversed(self.events), max(0, limit)))
        return dict(
            session_id=self.session,
            epoch=self.epoch,
            serial=self.serial,
            fault=self.fault,
            counts=dict(self.totals),
            evicted=self.serial - len(self.events),
            recent=deepcopy(recent[::-1]),
        )

    def _emit(self, event: str, **evidence: Any) -> int:
        self.serial += 1
        self.totals[event] += 1
        self.events.append(dict(id=self.serial, seq=self.stamp[0], game_time=self.stamp[1], event=event, **evidence))
        return self.serial

    def _sync(self, p: Any) -> Any:
        w = p._last_enriched
        if w is None:
            return None
        sid = p.control.session_id
        if sid != self.session or w.seq < self.stamp[0] or w.game_time < self.stamp[1]:
            reset = self.session is not None
            self._reset(self.events.maxlen or 256)
            self.epoch += 1
            self.session = sid
            if reset:
                # Do not relabel buffered errors from the prior game on a reset.
                old = getattr(p.port, "last_apply_errors", ()) or ()
                self.error_seq = max(
                    (x.get("error_seq", 0) for x in old if isinstance(x.get("error_seq"), int)), default=0
                )
        self.stamp = w.seq, w.game_time
        return w

    def submitted(self, p: Any, source: str, intents: Any, task: str | None = None) -> None:
        """Only final, post-coordination submissions. An accepted intent is not a completed action."""
        w = self._sync(p)
        if w is None:
            return
        runner = p.control.runner
        plan = runner.plan_id if task and runner.task == task else None
        own = {u.unit_ref: u for u in w.units if u.owner == 0}
        for intent in intents:
            key = intent.intent_id or ""
            target = intent.target
            refs = tuple(intent.unit_refs)
            local = self._emit(
                "submitted",
                source=source,
                plan_id=plan,
                task_id=task,
                intent_id=key,
                kind=intent.kind,
                type_ref=intent.type_ref,
                reason=intent.reason,
                units=list(refs),
                target=[target.x, target.y] if isinstance(target, Point2) else target,
                revision=p.control.revision,
            )
            # Default "intent:kind:type" values can collide even across nonadjacent frames.
            if not key or key.startswith("intent:"):
                self.totals["nonunique_id_submissions"] += 1
            else:
                if key in self.ids:
                    self.ids[key] = None
                    self._emit("ambiguous_id", intent_id=key)
                else:
                    self.ids[key] = local
                if len(self.ids) > 512:
                    self.ids.popitem(last=False)
            for ref in refs:
                if ref in self.tracking:
                    self._emit("superseded", unit=ref, submission=self.tracking.pop(ref)[0])
                if source != "tactical" or intent.kind not in {"move", "attack"} or not isinstance(target, Point2):
                    continue
                if ref not in own or ref in p.pool.user_leased:
                    self._emit("ownership_unknown", unit=ref, submission=local)
                elif len(self.tracking) < 256:
                    prior = matches(own[ref], intent.kind, target)
                    self.tracking[ref] = (local, intent.kind, target, w.game_time, prior)
                else:
                    self.totals["tracking_overflow"] += 1

    def frame(self, p: Any, driver_events: Any) -> None:
        w = self._sync(p)
        if w is None:
            return
        missing_cursor = False
        for error in getattr(p.port, "last_apply_errors", ()) or ():
            seq = error.get("error_seq")
            if not isinstance(seq, int):
                missing_cursor = True
                continue
            if seq <= self.error_seq:
                continue
            if seq > self.error_seq + 1:
                self._emit("error_gap", first=self.error_seq + 1, last=seq - 1)
            self.error_seq = seq
            key = error.get("intent_id")
            link = self.ids.get(key)
            self._emit(
                "rejected" if link else "unmatched_error",
                error_seq=seq,
                submission=link,
                intent_id=key,
                reason=str(error.get("reason", ""))[:150],
            )
            if link:
                self.tracking = {ref: v for ref, v in self.tracking.items() if v[0] != link}
        if missing_cursor and not self.unknown_errors:
            self._emit("error_history_uncertain")
        self.unknown_errors = missing_cursor
        # The current driver supplies a victim and at most an estimated attacker TYPE.
        # Enemy damage is contextual evidence, never proof that our specific order hit.
        for e in driver_events or ():
            event_id = e.get("event_id") if isinstance(e, dict) else e.event_id
            if not isinstance(event_id, int) or event_id <= self.last_event:
                continue
            self.last_event = event_id
            payload = e.get("payload", {}) if isinstance(e, dict) else e.payload
            kind = e.get("kind") if isinstance(e, dict) else e.kind
            if kind == "unit_took_damage" and payload.get("owner") == 1:
                self._emit(
                    "enemy_damage_seen",
                    event_id=event_id,
                    event_time=e.get("game_time") if isinstance(e, dict) else e.game_time,
                    victim=payload.get("unit_ref"),
                    amount=payload.get("amount"),
                    hit_confirmed=False,
                )
        if not self.tracking:
            return
        own = {u.unit_ref: u for u in w.units if u.owner == 0 and u.hp > 0}
        for ref, (link, kind, target, t0, prior) in list(self.tracking.items()):
            if ref in p.pool.user_leased or ref not in own:
                outcome = "ownership_lost"
            elif w.game_time - t0 > 20:
                outcome = "echo_unknown"
            elif w.game_time <= t0 or not matches(own[ref], kind, target):
                continue
            else:
                outcome = "order_already_present" if prior else "native_echo"
            self._emit(outcome, unit=ref, submission=link)
            self.tracking.pop(ref)

    def decision(self, p: Any) -> None:
        w = self._sync(p)
        if w is None:
            return
        s = p.executor.strategies.get(p.config.strategy_instance_id)
        if not s:
            if self.last_decision:
                self._emit("strategy_cleared")
                self.last_decision = None
            return
        b = s.variables.get("_battle", {})
        d = b.get("decision", {})
        op = b.get("operation", {})
        fresh = (
            s.status == "RUNNING"
            and d.get("time") == w.game_time == op.get("now")
            and op.get("revision") == p.control.revision
        )
        cmd = (d.get("command") or {}) if fresh else {}
        row = dict(
            strategy=s.ir.source.get("strategy_id"),
            status=s.status,
            phase=s.active_step_id,
            mode=cmd.get("mode"),
            reason=cmd.get("reason"),
            revision=p.control.revision,
        )
        if row != self.last_decision:
            self._emit("tactical_state", **row)
            self.last_decision = row
        if cmd.get("retained"):
            self._emit("orders_retained", count=cmd["retained"])

    def mission(self, p: Any, value: dict[str, Any] | None) -> None:
        if not value or self._sync(p) is None:
            return
        # Preserve the runner's original attribution limits. Count changes are not unit provenance.
        steps = [
            {
                k: r[k]
                for k in (
                    "command_id",
                    "action",
                    "type_ref",
                    "count",
                    "status",
                    "submitted",
                    "queued",
                    "prior_training",
                    "observed",
                )
                if k in r
            }
            for r in value["steps"]
        ]
        row = dict(plan_id=value["plan_id"], status=value["status"], index=value["index"], steps=steps)
        if row != self.last_mission:
            self._emit("mission_progress", **row)
            self.last_mission = row

    def attach(self, p: Any, payload: dict[str, Any]) -> None:
        self.mission(p, payload.get("mission"))
        payload["execution_receipts"] = self.snapshot()
