"""Read-only desktop-entry plan check; never starts SC2 or installs dependencies."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python", default=sys.executable, help="existing driver/API environment")
    args = parser.parse_args()
    result = subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-File",
            str(ROOT / "scripts/install_shortcuts.ps1"),
            "-PythonExe",
            args.python,
            "-PlanOnly",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=40,
    )
    if result.returncode:
        print(result.stderr, file=sys.stderr)
        return result.returncode
    plan = json.loads(result.stdout)
    assert plan["starts_client"] is False and plan["writes_shortcuts"] is False
    print(f"Entry plan OK: {len(plan['shortcuts'])} shortcuts; no client started or files created")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
