"""Q5: the cockpit polls one merged endpoint, on one timer, with a request timeout.

The dashboard used to issue six requests per second from `refresh()` plus three separate
5s timers.  These are source assertions: the behaviour itself is exercised by the API
contract tests (/api/live) and the node syntax gate; the polling topology is what regressed.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "browser" / "static"


def _source(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_dashboard_uses_the_merged_endpoint_only() -> None:
    state = _source("state.js")
    assert 'fetchJSON("/api/live")' in state
    for old in ("/api/state", "/api/history", "/api/projection", "/api/flow", "/api/macro"):
        assert f'fetchJSON("{old}")' not in state, f"{old} still polled separately"


def test_timers_are_merged_and_visibility_gated() -> None:
    app = _source("app.js")
    assert "setInterval(fastTick, 1000)" in app
    assert "setInterval(slowTick, 5000)" in app
    for old in ("setInterval(refreshPlanContext", "setInterval(refreshGameStatus", "setInterval(refreshLLMStatus"):
        assert old not in app, f"{old} timer was not merged"
    assert "visibilitychange" in app
    assert "document.hidden" in app


def test_fetch_has_an_abort_timeout() -> None:
    api = _source("api.js")
    assert "AbortController" in api
    assert "clearTimeout" in api


def test_planning_keeps_the_selected_map_across_rebuilds() -> None:
    planning = _source("planning.js")
    assert "const selected = select.value" in planning
    assert "select.value = selected" in planning


def test_the_javascript_still_parses() -> None:
    """The source assertions above are worthless if the files do not parse."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable; the frontend syntax check needs it")
    assert node is not None  # narrows for mypy; pytest.skip is NoReturn in practice
    for name in ("api.js", "state.js", "app.js", "planning.js", "hud.js"):
        proc = subprocess.run(
            [node, "--input-type=module", "--check"],
            input=(STATIC / name).read_bytes(),
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, f"{name}: {proc.stderr.decode('utf-8', 'replace')}"
