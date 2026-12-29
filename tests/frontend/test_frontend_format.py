"""Frontend pure-logic gate (005 U1/U2).

The cockpit's trust decisions (is this real data? did the game refuse my command?) live in
browser/static/format.js as pure functions precisely so they can be asserted here, in the
normal gate, instead of only being visible by looking at the page.

Node is an optional tool for this project, so a missing node skips the test rather than
loosening it - the same policy the driver tests use for burnysc2 (ADR-0030).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    "script",
    [
        "format.test.mjs",
        "controls.test.mjs",
        "mission.test.mjs",
        "review.test.mjs",
        "directive.test.mjs",
        "timing.test.mjs",
    ],
)
def test_cockpit_pure_logic_holds(script: str) -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable; the cockpit pure-logic assertions need it")
        return  # pytest.skip never returns, but mypy runs with follow_imports=skip and cannot know
    proc = subprocess.run(
        [node, str(Path(__file__).with_name(script))],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, f"cockpit assertions failed:\n{proc.stdout}\n{proc.stderr}"
    assert "assertions passed" in proc.stdout
