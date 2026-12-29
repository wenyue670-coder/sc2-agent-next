"""Stable game event and intent types.

Authoritative docs:
- ADR-0002 §5: game defines GameEvent and Intent; Intent never binds to SC2 APIs.
- ADR-0026: driver applies submitted intents on the next step and returns ApplyResult;
  session events flow through RuntimeSink.

These types are intentionally small and semantic; the driver owns the SC2 conversion.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from .coordinates import Point2

# Intent kinds: ADR-0002 §5 ("training, building, movement, attack, gathering").
INTENT_KIND_TRAIN = "train"
INTENT_KIND_BUILD = "build"
INTENT_KIND_MOVE = "move"
INTENT_KIND_ATTACK = "attack"
INTENT_KIND_GATHER = "gather"
INTENT_KIND_ABILITY = "ability"
INTENT_KIND_STOP = "stop"

# Session event kinds: ADR-0010 / ADR-0026.
SESSION_STARTING = "starting"
SESSION_STARTED = "started"
SESSION_STOPPING = "stopping"
SESSION_STOPPED = "stopped"
SESSION_CRASHED = "crashed"


def _immutable_mapping(value: Mapping[str, Any] | None) -> Mapping[str, Any]:
    if value is None:
        return MappingProxyType({})
    return MappingProxyType(dict(value))


@dataclass(frozen=True, slots=True)
class Intent:
    """Semantic "what the upper layer wants", never an SC2 command.

    ``submitted_seq`` is filled by the driver (or FakeGamePort) when the intent enters
    the next-step queue; it is how consumers prove the "next step, not current step"
    contract from ADR-0026 §3.
    """

    kind: str
    type_ref: str | None = None
    target: Point2 | str | None = None
    unit_refs: tuple[str, ...] = ()
    params: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))
    intent_id: str | None = None
    submitted_seq: int | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "unit_refs", tuple(self.unit_refs))
        object.__setattr__(self, "params", _immutable_mapping(self.params))
        if self.intent_id is None:
            # Deterministic local id until the driver assigns its own; never random.
            object.__setattr__(self, "intent_id", f"intent:{self.kind}:{self.type_ref or 'any'}")


@dataclass(frozen=True, slots=True)
class ApplyResult:
    """Driver's per-intent result: conflicts and failures are explicit."""

    intent_id: str
    ok: bool
    error_code: str | None = None
    message: str | None = None


@dataclass(frozen=True, slots=True)
class GameEvent:
    """Immutable game event; ``cursor`` is its monotonically increasing event id."""

    event_id: int
    seq: int
    game_time: float
    kind: str
    payload: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", _immutable_mapping(self.payload))


@dataclass(frozen=True, slots=True)
class SessionEvent:
    """Session lifecycle event pushed by the driver to RuntimeSink."""

    session_id: str
    kind: str
    game_time: float | None = None
    payload: Mapping[str, Any] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", _immutable_mapping(self.payload))
