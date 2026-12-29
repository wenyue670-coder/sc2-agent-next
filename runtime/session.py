"""Game session controller state machine (ADR-0010)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4


@dataclass(slots=True)
class GameSessionController:
    session_id: str | None = None
    status: str = "stopped"  # stopped | starting | running | stopping | crashed
    _started_request_ids: set[str] = field(default_factory=set)

    def start(self, request_id: str | None = None) -> dict[str, Any]:
        if request_id and request_id in self._started_request_ids:
            return {"session_id": self.session_id, "status": self.status, "duplicate": True}
        if self.status in ("starting", "running"):
            return {"session_id": self.session_id, "status": self.status, "duplicate": True}
        if self.status == "crashed":
            # A crashed session must not auto-restart; explicit start creates a new one.
            self.session_id = None
        self.status = "starting"
        if request_id:
            self._started_request_ids.add(request_id)
        self.session_id = uuid4().hex
        return {"session_id": self.session_id, "status": self.status}

    def mark_running(self) -> None:
        if self.status == "starting":
            self.status = "running"

    def stop(self) -> dict[str, Any]:
        if self.status in ("stopped", "stopping"):
            return {"status": self.status, "duplicate": True}
        self.status = "stopping"
        self.status = "stopped"
        # A finished session may be started again with the same request parameters (a
        # resident service is meant to run game after game); only a duplicate WITHIN a
        # live session is rejected.
        self._started_request_ids.clear()
        return {"status": "stopped"}

    def mark_crashed(self) -> None:
        if self.status in ("running", "starting"):
            self.status = "crashed"
            self._started_request_ids.clear()
