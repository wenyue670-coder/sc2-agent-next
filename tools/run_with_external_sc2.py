"""Run a real-machine tool against an already-running StarCraft II process.

Why this exists: on 2026-10-19 this machine (after the SC2 auto-update to Base98370) showed
SC2 launched by Python exiting immediately with code 536936448 (0x20010000), while the same
SC2_x64.exe started manually via ShellExecute/Start-Process worked and listened on its API
port. The WebSocket to a manually started SC2 is fine, so this wrapper starts nothing: it
monkey-patches ``sc2.sc2process.SC2Process`` to skip launch/cleanup and connect to the
externally provided process instead.

Usage (PowerShell starts SC2 first, then):

    $env:SC2_EXTERNAL_PORT = "59422"
    python tools/run_with_external_sc2.py tools/e2e_real.py 15 --strategy-ref worker_rush ...

The target tool must exit on its own (all e2e tools do); the caller kills the external SC2.
"""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from driver.external_sc2 import install  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print("usage: python tools/run_with_external_sc2.py <tool.py> [tool args...]", file=sys.stderr)
        return 2
    raw_port = os.environ.get("SC2_EXTERNAL_PORT")
    if not raw_port:
        print("SC2_EXTERNAL_PORT is not set", file=sys.stderr)
        return 2
    install(int(raw_port))
    target = argv[0]
    sys.argv = [target, *argv[1:]]
    runpy.run_path(target, run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
