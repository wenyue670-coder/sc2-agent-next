"""Project a single-session ledger into current duties and publish immutable snapshots."""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from typing import Any

from core.directive_ledger import AUTO, DirectiveLedger
from game.events import GameEvent
from planning.debrief import directive_debrief
from planning.directives import CATEGORY
from runtime.permit_view import tactical_mode


class DirectiveStore(DirectiveLedger):
    def observe_receipts(self, rows: list[dict]) -> None:
        """Record an existing tactical attack and its echo only for bound, eligible pressure windows.

        Native visibility is not damage attribution, task completion or proof of P1 causation.
        Never backfill an earlier window after a pause, change, transfer or alarm.
        """
        if self.ended:
            return
        for record in rows:
            if record.get("seq") != self.seq or record.get("game_time") != self.now:
                continue
            kind = record.get("event")
            if kind not in {"submitted", "native_echo"}:
                continue
            for window in self.active.values():
                if kind == "submitted" and record.get("source") == "tactical" and record.get("kind") == "attack":
                    touched = set(window["assigned"]).intersection(record.get("units", ()))
                    allowed = window["eligible"] and window["action"] == "压"
                    excluded = touched.difference(window["available"]) if allowed else touched
                    if excluded:
                        # Do not censor or undo the original action. Record only linked units.
                        self.disagreement_count += 1
                        self.disagreements.append(
                            dict(
                                seq=self.seq,
                                at=self.now,
                                receipt=record["id"],
                                window_id=window["window_id"],
                                team=window["team"],
                                units=sorted(excluded),
                                reason=window["blocked_by"]
                                or ("different_assignment" if not allowed else "unit_unavailable"),
                            )
                        )
                if not window["eligible"] or window["action"] != "压" or not window["available"]:
                    continue
                prior = window["first_order"]
                if (
                    kind == "submitted"
                    and prior is None
                    and record.get("source") == "tactical"
                    and record.get("kind") == "attack"
                ):
                    match = sorted(set(window["available"]).intersection(record.get("units", ())))
                    if match:
                        window["first_order"] = dict(receipt=record["id"], seq=self.seq, units=match)
                elif (
                    kind == "native_echo"
                    and prior
                    and window["first_proof"] is None
                    and record.get("submission") == prior["receipt"]
                    and record.get("unit") in prior["units"]
                ):
                    window["first_proof"] = dict(
                        receipt=record["id"], seq=self.seq, unit=record["unit"], kind="native_echo"
                    )

    def revision_changed(self, revision: int) -> None:
        if self.ended:
            return
        self.pressure = False
        self.safe_streak = 0
        self._record("control_revision", details={"revision": revision})

    def _task(self, team: str, order: str) -> dict:
        action = order
        layer = "long"
        if team in self.insertions:
            ticket, action, _ = self.insertions[team]
            layer = f"insert:{ticket}"
        for key, episode in self.alarms.items():
            if key != AUTO and episode.affects(team, order, tactical=False):
                layer = f"alarm:{key}"
                action = episode.orders.get(team, "家")
        # An explicit defensive destination is more specific than a generic fallback.
        # A temporary attack can never turn a noncombat role into an attack loophole.
        safe_override = layer != "long" and action in {"家", "矿", "工", "停"}
        if (
            AUTO in self.alarms
            and not safe_override
            and (action == "压" or self.alarms[AUTO].affects(team, order, tactical=True))
        ):
            layer = "emergency"
            action = "家"
        refs = self.bindings.get(team, ())
        valid = [
            u
            for u in refs
            if u not in self.personal and u not in self.leased and self.alive is not None and u in self.alive
        ]
        why = None
        if team in self.human:
            why = "manual"
        elif team in self.paused:
            why = "paused"
        elif refs and not valid:
            why = "leased" if all(u in self.leased for u in refs) else "unavailable"
        elif action == "压" and (self.stopped or self.wait_signal):
            why = "stopped"
        elif action == "停":
            why = "hold"
        elif action == "压" and (not self.pressure or self.alarms):
            why = "no_current_advance"
        allowed = why is None
        return dict(
            team=team,
            goal_version=self.goal_version,
            site=self.site,
            original=order,
            action=action,
            category=CATEGORY[action],
            layer=layer,
            eligible=allowed,
            blocked_by=why,
            available=[] if why in {"manual", "paused"} else valid,
            assigned=list(refs),
            symbolic=not refs,
        )

    def _project(self, reason: str) -> None:
        tasks = {} if self.ended else {k: self._task(k, a) for k, a in self.goal.plan.items()}
        for team, old in list(self.active.items()):
            if team in tasks and all(old[k] == v for k, v in tasks[team].items()):
                del tasks[team]
                continue
            self.active.pop(team)
            self.windows.append(
                dict(
                    **old,
                    end=self.now,
                    end_seq=self.seq,
                    closed_by=reason,
                    receipt_end=self.p0_cursor,
                    verdict="blocked" if not old["eligible"] else "unverified",
                )
            )
        for team, task in tasks.items():
            self.serial += 1
            self.active[team] = dict(
                **task,
                window_id=self.serial,
                task_id=f"{self.team_versions[team]}/{team}",
                start=self.now,
                start_seq=self.seq,
                opened_by=reason,
                receipt_start=self.p0_cursor,
                first_order=None,
                first_proof=None,
            )

    def view(self) -> dict:
        """'live' is the current assignment. Only 'eligible' has passed the shadow gates."""
        live = {
            k: v["action"] for k, v in self.active.items() if v["blocked_by"] in {None, "hold", "no_current_advance"}
        }
        duties = {}
        visible_claims = self.personal.intersection(self.alive or ())
        for a in self.alarms.values():
            duties.update(a.orders)
        return dict(
            name=self.goal.name,
            long=self.goal.plan.copy(),
            live=live,
            human=sorted(self.human),
            **({"individual": sorted(visible_claims)} if visible_claims else {}),
            plans={k: v.plan.copy() for k, v in self.plans.items()},
            temp=duties,
            crisis=bool(self.alarms),
        )

    def snapshot(self, *, full: bool = False) -> dict:
        opening = self.opening
        return dict(
            **self.view(),
            session_id=self.session_id,
            version=self.version,
            goal_version=self.goal_version,
            goal_id=self.goal_id,
            opening=dict(name=opening.name, text=opening.text, plan=opening.plan.copy()) if opening else None,
            text=self.goal.text,
            game_time=self.now,
            seq=self.seq,
            site=self.site,
            ended=self.ended,
            mode="shadow",
            can_dispatch=False,
            stop_attack=self.stopped or self.wait_signal,
            awaiting_player_signal=self.wait_signal,
            minimize_losses=self.low_loss,
            paused=sorted(self.paused),
            alarms=list(self.alarms),
            insertions=dict(self.insertions),
            tasks=deepcopy(self.active),
            rejected=self.bad_input,
            disagreement_count=self.disagreement_count,
            disagreements=deepcopy(list(self.disagreements)[-32 if full else -4 :]),
            debrief=directive_debrief(
                self.windows, self.audit, self.serial - len(self.active), self.audit_count, full=full
            ),
        )


class DirectiveObserver:
    """Read-only adapter. Use the existing pipeline mutex, never its order port."""

    def __init__(self, session_id: str) -> None:
        self.store = DirectiveStore(session_id)
        self.fault: str | None = None
        self.control_revision: int | None = None

    def sync(
        self,
        p: Any,
        *,
        frame: bool = False,
        ended: bool = False,
        stop: bool = False,
        driver_events: Sequence[GameEvent] = (),
    ) -> None:
        sid = p.control.session_id
        w = p._last_enriched
        s = self.store
        if sid != s.session_id or (frame and w is not None and (w.seq < s.seq or w.game_time < s.now)):
            self.store = s = DirectiveStore(sid, version=s.version + 1 if sid == s.session_id else 0)
            self.fault = None
            self.control_revision = None
        if self.fault:
            return
        if self.control_revision is not None and self.control_revision != p.control.revision:
            s.revision_changed(p.control.revision)
        self.control_revision = p.control.revision
        if stop:
            s.stop_attack()
        if w is None:
            return
        leased = set(p.pool.user_leased)
        if not frame:
            s.ownership(leased)
            return
        mode = tactical_mode(p, w)
        danger = True if mode in {"withdraw", "defend", "retreat"} else False if mode == "advance" else None
        alive = {u.unit_ref for u in w.units if u.owner == 0}
        # The derived unit_lost event also fires for a gap in the observations.
        # Only an explicit driver death for an absent friendly unit can retire a claim.
        destroyed = frozenset(
            ref
            for e in driver_events
            if isinstance(e, GameEvent)
            and e.kind == "unit_died"
            and e.payload.get("owner") == 0
            and s.now <= e.game_time <= w.game_time
            and isinstance(ref := e.payload.get("unit_ref"), str)
            and ref not in alive
        )
        receipts = p.control.receipts
        if receipts and (receipts.session != sid or receipts.fault):
            receipts = None
        cursor = s.p0_cursor
        s.frame(
            w.game_time,
            seq=w.seq,
            danger=danger,
            advance=mode == "advance",
            leased=leased,
            alive=alive,
            destroyed=destroyed,
            ended=ended,
            receipt_cursor=receipts.serial if receipts else cursor,
        )
        if receipts and receipts.serial > cursor:
            batch = []
            for row in reversed(receipts.events):
                if row["id"] <= cursor:
                    break
                batch.append(row)
            s.observe_receipts(batch[::-1])

    def publish(self, p: Any, payload: dict | None = None, *, change: dict | None = None, **flags: Any) -> dict | None:
        result = None
        try:
            self.sync(p, **flags)
            if self.fault is None:
                if change is not None:
                    result = self.store.apply(change)
                view = self.store.snapshot()
        except Exception as exc:
            self.fault = type(exc).__name__
        if self.fault:
            view = dict(mode="shadow", can_dispatch=False, fault=self.fault, tasks={}, live={})
            result = dict(ok=False, error="shadow_fault")
        if payload is not None:
            payload["directive_shadow"] = view
        elif p.latest_state:
            with p._lock:
                p.latest_state = {**p.latest_state, "directive_shadow": view}
        return result
