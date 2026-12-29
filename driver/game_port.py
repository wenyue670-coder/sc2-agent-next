"""The GamePort contract every SC2 adapter implements (ADR-0026).

RealSc2GamePort is the production adapter. The fake loop and GamePortImpl wrapper were
never wired into the live path and were deleted in the 2026-10-18 zombie-layer cleanup.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence

from game.events import ApplyResult, GameEvent, Intent
from game.state import RawGameState


class Sc2GamePort(ABC):
    """The port contract every SC2 adapter implements (ADR-0026).

    This used to describe itself as an M0 stub that M8 would replace. M8 arrived:
    RealSc2GamePort implements all five methods, and the base class is not waiting to be
    replaced - it is the interface. Saying otherwise made a finished piece of the design
    read like an unfinished one.

    Abstract rather than NotImplementedError-raising, so a subclass that forgets a method
    fails at construction rather than in the middle of a live game.
    """

    @abstractmethod
    def start(self) -> None:
        """Begin the game. May block until the match ends (see RealSc2GamePort)."""

    @abstractmethod
    def stop(self) -> None:
        """Stop the game, where the adapter can. May be a documented no-op (ADR-0034)."""

    @abstractmethod
    def submit_intents(self, intents: Sequence[Intent]) -> Sequence[ApplyResult]:
        """Queue semantic intents. Queuing is not execution: see last_apply_errors."""

    @abstractmethod
    def events(self, cursor: int) -> Sequence[GameEvent]:
        """Driver-level events after cursor (ADR-0035)."""

    @abstractmethod
    def consume_events(self) -> list[GameEvent]:
        """Drain the buffered driver events at a frame boundary."""

    @abstractmethod
    def read(self) -> RawGameState | None:
        """Latest snapshot, or None when the adapter pushes to a sink instead."""
