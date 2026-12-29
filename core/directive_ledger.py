"""Single-writer, session-scoped directive ledger. It never dispatches game orders."""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from collections import OrderedDict, deque
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError

from planning.decision_context import ContextError
from planning.directives import Alarm, Change, Directive, Goal

AUTO = "@tactical"


class DirectiveLedger(ABC):
    """The accepted goal, temporary duties and ownership have separate lifetimes."""

    def __init__(self, session_id: str, *, version: int = 0) -> None:
        self.session_id = session_id
        self.version = version
        self.goal_version = 0
        self.goal_id: str | None = None
        self.team_versions: dict[str, int] = {}
        self.opening: Goal | None = None
        self.goal = Goal()
        self.plans: dict[str, Goal] = {}
        self.history: deque[Goal] = deque(maxlen=64)
        self.human: set[str] = set()
        self.personal: set[str] = set()
        self.paused: set[str] = set()
        self.stopped = False
        self.wait_signal = False
        self.low_loss = False
        self.site = "home"
        self.alarms: dict[str, Alarm] = {}
        self.insertions: dict[str, tuple[str, str, float]] = {}
        self.bindings: dict[str, tuple[str, ...]] = {}
        self.leased: frozenset[str] = frozenset()
        self.alive: frozenset[str] | None = None
        self.now = 0.0
        self.seq = -1
        self.pressure = False
        self.safe_streak = 0
        self.safe_at = -1.0
        self.ended = False
        self.seen: OrderedDict[str, tuple[Change, int]] = OrderedDict()
        self.audit: deque[dict[str, Any]] = deque(maxlen=512)
        self.windows: deque[dict[str, Any]] = deque(maxlen=512)
        self.active: dict[str, dict[str, Any]] = {}
        self.serial = 0
        self.audit_count = 0
        self.p0_cursor = 0
        self.disagreements: deque[dict[str, Any]] = deque(maxlen=32)
        self.disagreement_count = 0
        self.bad_input = 0

    @abstractmethod
    def _project(self, reason: str) -> None:
        """Rebuild current duties before publishing a ledger change."""

    def _record(self, reason: str, *, change: Change | None = None, details: Any = None) -> None:
        self.version += 1
        self.audit_count += 1
        self._project(reason)
        self.audit.append(
            dict(
                version=self.version,
                at=self.now,
                goal_version=self.goal_version,
                reason=reason,
                event_id=change.event_id if change else None,
                details=change.payload.model_dump(exclude_unset=True) if change else details,
            )
        )

    def _deny(self, reason: str) -> dict:
        self.bad_input += 1
        return dict(ok=False, error=reason, version=self.version)

    def apply(self, data: dict) -> dict:
        """Trust boundary inside the in-process adapter. A candidate alone is never a commit."""
        try:
            change = Change.model_validate(data)
        except ValidationError:
            return self._deny("invalid")
        if change.session_id != self.session_id:
            return self._deny("session")
        if self.ended:
            return self._deny("ended")
        if change.event_id in self.seen:
            original, at = self.seen[change.event_id]
            if change != original:
                return self._deny("id_collision")
            return dict(ok=True, duplicate=True, version=self.version, applied_at=at)
        if change.basis != self.version:
            return self._deny("stale")
        d = change.payload
        if not change.confirmed or change.source == "candidate":
            return self._deny("unconfirmed")
        if (change.source == "observation") != (d.cmd in {"start", "clear"}):
            return self._deny("authority")
        reason = self._check(d)
        if reason:
            return self._deny(reason)
        if d.cmd not in {"query", "abort"}:
            if d.cmd not in {"save", "drop"}:
                # A prior tactical observation cannot authorize a new task.
                self.pressure = False
            self._change(d, change.event_id)
            self._record(d.cmd, change=change)
        self.seen[change.event_id] = (change, self.version)
        if len(self.seen) > 1024:
            self.seen.popitem(last=False)
        return dict(ok=True, version=self.version, applied_at=self.version, duplicate=False)

    def _check(self, d: Directive) -> str | None:
        op, team, name = d.cmd, d.team, d.name
        if op == "resume_attack" and self.wait_signal:
            return "player_signal_required"
        if op == "open" and self.opening is not None:
            return "already_opened"
        if op == "save" and name not in self.plans and len(self.plans) >= 32:
            return "catalog_full"
        if op == "drop" and name == self.goal.name:
            return "active_plan"
        if op in {"run", "drop"} and name not in self.plans:
            return "missing_plan"
        if op == "undo" and not self.history:
            return "no_undo"
        if op == "start" and (d.episode in self.alarms or len(self.alarms) >= 16):
            return "invalid_alarm"
        if op in {"clear", "temp"} and d.episode not in self.alarms:
            return "missing_alarm"
        if d.scope and not set(d.scope) <= self.goal.plan.keys():
            return "unknown_scope"
        if team and team not in self.goal.plan and not (op == "give" and team in self.human):
            return "unknown_team"
        if op == "temp" and (scope := self.alarms[d.episode].scope) and team not in scope:
            return "outside_scope"
        if op == "insert" and (d.until is None or d.until <= self.now):
            return "expired"
        if op == "finish":
            insertion = self.insertions.get(team) if team else None
            if not insertion or insertion[0] != d.ticket:
                return "wrong_ticket"
        if op == "bind":
            assert d.refs is not None
            requested = set(d.refs)
            if any(not requested.isdisjoint(refs) for k, refs in self.bindings.items() if k != team):
                return "already_bound"
        return None

    def _change(self, d: Directive, event_id: str) -> None:
        # Directive.check_shape has already validated the required fields for each command.
        op, team, name = d.cmd, d.team, d.name
        if op == "save":
            assert name is not None and d.plan is not None
            self.plans[name] = Goal(name, dict(d.plan), d.text or name)
        elif op == "drop":
            assert name is not None
            del self.plans[name]
        elif op in {"open", "run", "edit", "undo", "cancel"}:
            previous = self.goal
            if op == "undo":
                self.goal = self.history.pop()
            elif op == "cancel":
                # A cancellation is a barrier. Undo may never revive a cancelled assignment.
                self.history.clear()
                keep = {k: v for k, v in previous.plan.items() if team and k != team}
                self.goal = Goal(previous.name, keep, previous.text) if keep else Goal()
            else:
                if previous.plan:
                    self.history.append(previous)
                if op == "edit":
                    assert team is not None and d.action is not None
                    self.goal = Goal(previous.name, {**previous.plan, team: d.action}, d.text or previous.text)
                elif op == "open":
                    assert name is not None and d.plan is not None
                    self.wait_signal = d.wait_signal
                    self.low_loss = d.low_loss
                    if self.wait_signal:
                        self.pressure = False
                    self.goal = Goal(name, dict(d.plan), d.text or name)
                else:
                    assert name is not None
                    self.goal = self.plans[name]
                if self.opening is None:
                    self.opening = self.goal
                    self.goal_id = event_id
            self.goal_version += 1
            self.team_versions = {
                k: self.team_versions[k]
                if previous.plan.get(k) == v and op not in {"run", "open"}
                else self.goal_version
                for k, v in self.goal.plan.items()
            }
            # A permanent order supersedes an ordinary insertion, never a safety alarm.
            for k in list(self.insertions):
                if (
                    op in {"run", "open"}
                    or (k == team and op in {"edit", "cancel"})
                    or previous.plan.get(k) != self.goal.plan.get(k)
                ):
                    self.insertions.pop(k)
            for k in previous.plan.keys() - self.goal.plan.keys():
                self.bindings.pop(k, None)
                self.paused.discard(k)
                for alarm in self.alarms.values():
                    alarm.orders.pop(k, None)
        elif op == "start":
            self.alarms[d.episode] = Alarm(frozenset(d.scope) if d.scope else None)
        elif op == "temp":
            assert team is not None and d.action is not None
            self.alarms[d.episode].orders[team] = d.action
        elif op == "clear":
            del self.alarms[d.episode]
        elif op == "insert":
            assert team is not None and d.action is not None and d.until is not None
            self.insertions[team] = (event_id, d.action, d.until)
        elif op in {"finish", "take", "give", "pause", "resume", "bind"}:
            assert team is not None
            if op == "finish":
                del self.insertions[team]
            elif op == "take":
                self.human.add(team)
            elif op == "give":
                self.human.discard(team)
            elif op == "pause":
                self.paused.add(team)
            elif op == "resume":
                self.paused.discard(team)
            else:
                assert d.refs is not None
                self.bindings[team] = tuple(d.refs)
        elif op == "resume_attack":
            self.stopped = False
        elif op == "rebase":
            assert d.site is not None
            self.site = d.site

    def personal_control(self, refs: Iterable[str], claim: bool) -> None:
        selected = set(refs)
        if (
            not selected
            or not selected.issubset(self.alive or ())
            or (not claim and not selected.issubset(self.personal))
        ):
            raise ContextError("选中单位不在对应的接管范围内。")
        if claim:
            self.personal.update(selected)
        else:
            self.personal.difference_update(selected)
        self.pressure = False
        self._record("claim" if claim else "release", details=sorted(selected))

    def recover_site(self, site: str) -> None:
        if self.ended or not self.goal_id:
            raise ContextError("失效的指挥委托。")
        self.site = site
        self.pressure = False
        self._record("recovery_rebase", details={"site": site, "goal_id": self.goal_id})

    def signal_attack(self, session, goal, version, allow, at):
        """Trusted player event only. A signal does not create a pressure goal or a permit."""
        from planning.directive_evidence import eligible

        if (
            self.ended
            or not self.wait_signal
            or session != self.session_id
            or goal != self.goal_id
            or type(at) not in (int, float)
            or not math.isfinite(at)
            or at < 0
            or type(version) is not int
            or allow is not True
            or not eligible("主压4", {"4": (allow, version, at)}, self.goal_version, self.now)
        ):
            return False
        self.wait_signal = False
        self.pressure = False
        self._record("restriction_released")
        return True

    def stop_attack(self) -> None:
        if not self.ended and not self.stopped:
            self.pressure = False
            self.stopped = True
            self._record("stop_attack")

    def ownership(self, leased: set[str]) -> None:
        if not self.ended and (changed := self._owners(leased, None)):
            self.pressure = False
            self._record("ownership", details=sorted(changed))

    def _owners(self, leased: set[str], alive: set[str] | None) -> set[str]:
        available = frozenset(alive) if alive is not None else self.alive
        refs = {u for units in self.bindings.values() for u in units}
        changed = (self.leased ^ leased) & refs
        if self.alive != available:
            # A missing observation is neither death evidence nor a player handback.
            # Invalidate old previews on disappearance/reappearance, keeping the claim.
            changed |= ((self.alive or frozenset()) ^ (available or frozenset())) & (refs | self.personal)
            if self.alive is None:
                changed |= refs
        self.leased = frozenset(leased)
        self.alive = available
        return set(changed)

    def frame(
        self,
        t: float,
        *,
        seq: int,
        danger: bool | None = None,
        advance: bool = False,
        leased: set[str] | None = None,
        alive: set[str] | None = None,
        destroyed: frozenset[str] = frozenset(),
        ended: bool = False,
        receipt_cursor: int = 0,
    ) -> None:
        """None means unknown, not clearance. Count separate safe observations only."""
        if self.ended or seq <= self.seq or not math.isfinite(t) or t < self.now:
            return
        self.now = t
        self.seq = seq
        # Window cursor bounds are (previous observation, last included observation].
        # Update only after closing the previous projection and opening this frame's.
        if ended:
            self.ended = True
            self.pressure = False
            self._record("ended")
            self.p0_cursor = receipt_cursor
            return
        # Apply the whole observation together. No ephemeral, eligible window can
        # slip between a handback, an expired order and an alarm on the same frame.
        owners = self._owners(leased if leased is not None else set(self.leased), alive)
        if destroyed:
            owners |= self.personal.intersection(destroyed)
            self.personal.difference_update(destroyed)
        expired = []
        for team, (ticket, _, deadline) in list(self.insertions.items()):
            if deadline <= t:
                del self.insertions[team]
                expired.append(dict(team=team, ticket=ticket, deadline=deadline))
        before = AUTO in self.alarms
        if danger is True:
            self.alarms.setdefault(AUTO, Alarm(None))
            self.safe_streak = 0
            self.safe_at = t
        elif danger is False and before:
            if t > self.safe_at:
                self.safe_streak += 1
                self.safe_at = t
                if self.safe_streak >= 2:
                    self.alarms.pop(AUTO)
                    self.safe_streak = 0
        else:
            self.safe_streak = 0
        allow = bool(not self.wait_signal and advance and danger is False and AUTO not in self.alarms)
        flipped = before != (AUTO in self.alarms)
        if flipped or self.pressure != allow or expired or owners:
            self.pressure = allow
            reason = "timeout" if expired else ("ownership" if owners else "tactical_state")
            if flipped:
                reason = "all_clear" if before else "emergency"
            self._record(reason, details=dict(advance=allow, expired=expired, ownership=sorted(owners)))

        self.p0_cursor = receipt_cursor
