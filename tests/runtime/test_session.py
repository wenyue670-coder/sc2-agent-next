"""Game session controller tests (ADR-0010)."""

from __future__ import annotations

from runtime.session import GameSessionController


def test_start_idempotent_same_request() -> None:
    c = GameSessionController()
    r1 = c.start(request_id="req1")
    r2 = c.start(request_id="req1")
    assert r1["session_id"] == r2["session_id"]
    assert r2["duplicate"] is True


def test_start_while_running_returns_current() -> None:
    c = GameSessionController()
    c.start(request_id="req1")
    c.mark_running()
    r = c.start(request_id="req2")
    assert r["status"] == "running"
    assert r["duplicate"] is True


def test_stop_idempotent() -> None:
    c = GameSessionController()
    c.start()
    c.mark_running()
    assert c.stop()["status"] == "stopped"
    assert c.stop()["duplicate"] is True


def test_same_request_id_can_start_again_after_the_session_stops() -> None:
    """A resident service runs game after game; 'duplicate' guards only live sessions."""
    c = GameSessionController()
    c.start(request_id="req1")
    c.mark_running()
    c.stop()
    restarted = c.start(request_id="req1")
    assert restarted.get("duplicate") is not True
    assert restarted["status"] == "starting"


def test_crash_no_auto_restart() -> None:
    c = GameSessionController()
    c.start()
    c.mark_running()
    c.mark_crashed()
    assert c.status == "crashed"
    # Explicit start after crash creates a fresh session.
    r = c.start(request_id="new")
    assert r["status"] == "starting"
