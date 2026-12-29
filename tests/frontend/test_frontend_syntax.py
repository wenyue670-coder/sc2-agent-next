"""Every cockpit module must at least parse (005).

Nothing in the gate looked at the browser sources, so a syntax error in the cockpit would ship
with a fully green pytest run and only show up as a blank page.  The pure-logic tests only cover
format.js, so this checks all of them.

The source is fed to node over stdin as UTF-8 bytes: no temp files (the sandboxed CI user cannot
always create them) and no shell in between to mangle the Chinese strings.

Node is optional for this project, so a missing node skips instead of loosening (ADR-0030).
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "browser" / "static"


def test_every_cockpit_module_parses() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable; the frontend syntax check needs it")
        return  # pytest.skip never returns, but mypy runs with follow_imports=skip
    sources = sorted(STATIC.glob("*.js"))
    assert sources, "the cockpit must have modules to check"
    failures: list[str] = []
    for source in sources:
        proc = subprocess.run(
            [node, "--input-type=module", "--check"],
            input=source.read_bytes(),
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            failures.append(f"{source.name}: {' | '.join(detail[:3])}")
    assert not failures, "cockpit modules with syntax errors: " + "; ".join(failures)


def test_the_check_would_actually_fail_on_broken_syntax() -> None:
    """Negative verification: a checker that passes everything is not a checker."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node unavailable; the frontend syntax check needs it")
        return
    proc = subprocess.run(
        [node, "--input-type=module", "--check"],
        input=b"export const broken = ;",
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode != 0
