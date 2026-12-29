"""Macro command queue: the commands a player asked for that cannot run yet.

Kept out of LivePipeline because that file is at its size budget (tests/architecture/
test_module_budget.py) and this is a self-contained data structure with its own invariant:
the quantity the player asked for must survive, whether it arrives as one payload carrying
count=n or as n identical payloads carrying count=1.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

# Quantity per macro command is spent at most this many per call; the queue keeps the rest.
MACRO_COUNT_CAP = 8


def _count_of(payload: dict[str, Any]) -> int:
    return max(1, int(payload.get("count", 1) or 1))


def _key_of(payload: dict[str, Any]) -> tuple[Any, ...]:
    return (payload.get("task_id"), payload.get("source"), payload.get("command"), payload.get("type_ref"))


class MacroQueue:
    """Pending macro commands, merged within a task by (command, type_ref) with summed quantities.

    The key excludes count on purpose: the call sites enqueue the same payload n times, so
    keying on count would collapse them anyway and still lose the quantity (006 P0-3).
    Repeats therefore merge into one entry whose count is the sum: a player who says
    "造三个机枪兵" twice while the queue is stalled has asked for six, not one.
    """

    def __init__(self) -> None:
        self._pending: list[dict[str, Any]] = []

    def __len__(self) -> int:
        return len(self._pending)

    def __bool__(self) -> bool:
        return bool(self._pending)

    def entries(self) -> list[dict[str, Any]]:
        """A copy of the queued payloads; the queue keeps owning the originals."""
        return [dict(payload) for payload in self._pending]

    def total(self) -> int:
        """How many commands are really left to execute (one entry may carry several)."""
        return sum(_count_of(payload) for payload in self._pending)

    def cancel_tasks(self, task_ids: set[str]) -> int:
        before = self.total()
        self._pending = [e for e in self._pending if e.get("task_id") not in task_ids]
        return before - self.total()

    def enqueue(self, payload: dict[str, Any]) -> None:
        """Queue one request, merging it into an existing entry with the same key."""
        count = _count_of(payload)
        key = _key_of(payload)
        for pending in self._pending:
            if _key_of(pending) == key:
                pending["count"] = _count_of(pending) + count
                return
        self._pending.append({**payload, "count": count})

    def drain(self, run: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        """Spend the queue; a command that still cannot run stays queued in full.

        The runner spends at most MACRO_COUNT_CAP per call, so an accumulated count larger
        than the cap is spent over several drains rather than clamped away. A call that
        reports failure spent nothing, so its whole count goes back untouched.
        """
        pending = self._pending
        self._pending = []
        for payload in pending:
            count = _count_of(payload)
            step = (
                1 if payload.get("command") in {"expand", "build_air", "build_supply"} else min(count, MACRO_COUNT_CAP)
            )
            result = run({**payload, "count": step})
            if not result.get("ok"):
                self.enqueue({**payload, "count": count})
            elif count > step:
                self.enqueue({**payload, "count": count - step})
