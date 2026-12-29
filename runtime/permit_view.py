"""Opt-in, subtractive permit check at the tactical submit boundary. Never invents an attack."""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Iterable, Mapping
from dataclasses import replace
from typing import Protocol, TypedDict

from game import GameState
from game.events import Intent
from game.ports import GamePort
from runtime.executor import FlowRuntimeExecutor
from runtime.unit_pool import UnitPool


class _Ledger(Protocol):
    session_id: str
    seq: int
    now: float
    ended: bool
    stopped: bool
    wait_signal: bool
    personal: set[str]
    human: set[str]
    paused: set[str]
    bindings: dict[str, tuple[str, ...]]
    insertions: dict[str, tuple[str, str, float]]

    @property
    def active(self) -> Mapping[str, Mapping[str, object]]: ...

    @property
    def alarms(self) -> Collection[str]: ...

    @property
    def goal(self) -> _Goal: ...


class _Goal(Protocol):
    @property
    def plan(self) -> Mapping[str, str]: ...


class _Observer(Protocol):
    fault: str | None

    @property
    def store(self) -> _Ledger: ...


class _Control(Protocol):
    session_id: str
    revision: int

    @property
    def directives(self) -> _Observer | None: ...


class _Config(Protocol):
    strategy_instance_id: str


class PermitSource(Protocol):
    """Only the pipeline attributes read here. Runtime must not import core."""

    executor: FlowRuntimeExecutor | None
    pool: UnitPool | None
    port: GamePort | None

    @property
    def config(self) -> _Config: ...

    @property
    def control(self) -> _Control: ...


class PermitEvent(TypedDict):
    seq: int
    at: float
    kind: str
    mode: str | None
    blocked: dict[str, str]


def tactical_mode(p: PermitSource, w: GameState) -> str | None:
    return native_mode(p, w)


def native_mode(p: PermitSource, w: GameState) -> str | None:
    if p.executor is None:
        return None
    strategy = p.executor.strategies.get(p.config.strategy_instance_id)
    mode = None
    if strategy and strategy.status == "RUNNING":
        b = strategy.variables.get("_battle", {})
        d = b.get("decision", {})
        op = b.get("operation", {})
        if d.get("time") == w.game_time == op.get("now") and op.get("revision") == p.control.revision:
            tactical = d.get("command") or {}
            mode = "defend" if tactical.get("alarm") in {"breach", "defend"} else tactical.get("mode")
    return mode if isinstance(mode, str) else None


class PermitView:
    """Only explicitly bound units and explicit personal takeovers are within scope."""

    def __init__(self, session: str) -> None:
        self.session = session
        self.roster: dict[str, str] = {}
        self.events: deque[PermitEvent] = deque(maxlen=128)

    def bind(self, team: str, refs: Iterable[str]) -> None:
        # Swap bindings explicitly. Units released from this team return to normal local control.
        self.roster = {k: v for k, v in self.roster.items() if v != team}
        self.roster.update(dict.fromkeys(refs, team))

    def filter(
        self, p: PermitSource, w: GameState, intents: Iterable[Intent], *, observed: bool = False
    ) -> list[Intent]:
        observer = p.control.directives
        pool = p.pool
        if observer is None or pool is None or p.port is None:
            return []
        s = observer.store
        live = tactical_mode(p, w)
        invalid = (
            self.session != p.control.session_id
            or s.session_id != self.session
            or s.ended
            or observer.fault
            or p.port.last_result
            or (w.seq != s.seq if observed else w.seq <= s.seq)
            or w.game_time < s.now
        )

        def deny(ref: str, intent: Intent) -> str | None:
            if ref in s.personal or ref in pool.user_leased:
                return "personal"
            team = self.roster.get(ref)
            if not team:
                return None
            if invalid:
                return "stale"
            if team in s.human or team in s.paused:
                return "manual" if team in s.human else "paused"
            if ref not in s.bindings.get(team, ()) or team not in s.goal.plan:
                return "cancelled"
            current = s.active.get(team)
            if not current or current["action"] == "停":
                return "hold"
            if intent.kind == "attack" or (live == "advance" and intent.kind == "move"):
                if s.stopped or s.wait_signal or s.alarms or live != "advance":
                    return "no_current_advance"
                if current["action"] != "压" or s.goal.plan[team] != "压":
                    return "outside_pressure_scope"
                if team in s.insertions and s.insertions[team][2] <= w.game_time:
                    return "expired"
            return None

        allowed = []
        for intent in intents:
            if not intent.unit_refs:
                if intent.kind == "attack" and (
                    self.roster or (s.personal and any(u.owner == 0 and u.unit_ref in s.personal for u in w.units))
                ):
                    self.events.append(
                        PermitEvent(
                            seq=w.seq, at=w.game_time, kind=intent.kind, mode=live, blocked={"?": "unknown_scope"}
                        )
                    )
                    continue
                allowed.append(intent)
                continue
            blocked = {r: why for r in intent.unit_refs if (why := deny(r, intent))}
            if not blocked:
                allowed.append(intent)
                continue
            self.events.append(PermitEvent(seq=w.seq, at=w.game_time, kind=intent.kind, mode=live, blocked=blocked))
            remaining = tuple(r for r in intent.unit_refs if r not in blocked)
            if remaining:
                allowed.append(replace(intent, unit_refs=remaining))
        return allowed
