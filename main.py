"""Unified project entry point.

Usage:
    python main.py                     # default: play
    python main.py play --game-seconds 120 --overlay
    python main.py check
    python main.py e2e 15
    python main.py e2e-worker-rush 20 --race terran
    python main.py e2e-events 30 --race terran
    python main.py e2e-micro 15
    python main.py e2e-transport 20
    python main.py e2e-cancel 20
    python main.py e2e-kiting 30
    python main.py e2e-build 20
    python main.py e2e-morph 20
    python main.py e2e-research 25
    python main.py e2e-squad 30
    python main.py e2e-cancel-build 25
    python main.py e2e-cancel-research 25
    python main.py e2e-cancel-morph 25
    python main.py e2e-morph-nongas 25
    python main.py e2e-morph-overseer 30
    python main.py ui-sim --base-url http://127.0.0.1:8000 --visual
    python main.py overlay --port 8000 --click-through
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

_USAGE = """\
sc2_agent_next - unified launcher

Usage:
  python main.py [command] [args...]

Commands:
  play      Start real game + cockpit + optional overlay (default)
  check     Run Chinese environment self-check
  e2e       Run real-machine E2E smoke test
  e2e-worker-rush Run real-machine worker-rush ATTACK target semantics test
  e2e-events Run real-machine game event test (engaged / under_attack / unit_lost)
  e2e-micro Run real-machine micro-operation E2E smoke test
  e2e-transport Run real-machine transport load/unload E2E smoke test
  e2e-cancel Run real-machine cancel production E2E smoke test
  e2e-kiting Run real-machine kiting/stutter-step E2E smoke test
  e2e-build Run real-machine build E2E smoke test
  e2e-morph Run real-machine morph E2E smoke test
  e2e-research Run real-machine research E2E smoke test
  e2e-squad Run real-machine multi-unit coordinated micro E2E smoke test
  e2e-cancel-build Run real-machine cancel under-construction build E2E smoke test
  e2e-cancel-research Run real-machine cancel research E2E smoke test
  e2e-cancel-morph Run real-machine cancel morph E2E smoke test
  e2e-morph-nongas Run real-machine non-gas morph E2E smoke test
  e2e-morph-overseer Run real-machine Overlord->Overseer morph E2E smoke test
  ui-sim    Simulate human UI/API operations
  overlay   Open desktop HUD overlay

Run 'python main.py play --help' for play options.
"""


def _run(script: str, args: list[str]) -> int:
    cmd = [sys.executable, str(ROOT / script), *args]
    return subprocess.call(cmd)


def main() -> int:
    args = sys.argv[1:]

    if not args:
        return _run("run.py", [])

    if args[0] in ("-h", "--help"):
        print(_USAGE)
        return 0

    command, rest = args[0], args[1:]

    if command == "play":
        return _run("run.py", rest)
    if command == "check":
        return _run("tools/check_env.py", [])
    if command == "e2e":
        return _run("tools/e2e_real.py", rest)
    if command == "e2e-worker-rush":
        return _run("tools/e2e_worker_rush_target.py", rest)
    if command == "e2e-events":
        return _run("tools/e2e_events_real.py", rest)
    if command == "e2e-micro":
        return _run("tools/e2e_micro_real.py", rest)
    if command == "e2e-transport":
        return _run("tools/e2e_transport_real.py", rest)
    if command == "e2e-cancel":
        return _run("tools/e2e_cancel_real.py", rest)
    if command == "e2e-kiting":
        return _run("tools/e2e_kiting_real.py", rest)
    if command == "e2e-build":
        return _run("tools/e2e_build_real.py", rest)
    if command == "e2e-morph":
        return _run("tools/e2e_morph_real.py", rest)
    if command == "e2e-research":
        return _run("tools/e2e_research_real.py", rest)
    if command == "e2e-squad":
        return _run("tools/e2e_squad_real.py", rest)
    if command == "e2e-cancel-build":
        return _run("tools/e2e_cancel_build_real.py", rest)
    if command == "e2e-cancel-research":
        return _run("tools/e2e_cancel_research_real.py", rest)
    if command == "e2e-cancel-morph":
        return _run("tools/e2e_cancel_morph_real.py", rest)
    if command == "e2e-morph-nongas":
        return _run("tools/e2e_morph_nongas_real.py", rest)
    if command == "e2e-morph-overseer":
        return _run("tools/e2e_morph_overseer_real.py", rest)
    if command == "ui-sim":
        return _run("tools/ui_human_sim.py", rest)
    if command == "overlay":
        return _run("tools/hud_overlay.py", rest)

    print(f"Unknown command: {command}", file=sys.stderr)
    print(_USAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
