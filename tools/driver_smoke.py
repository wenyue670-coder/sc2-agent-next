r"""Minimal burnysc2 real-machine smoke test.

Usage:
    set SC2PATH=...
    python tools/driver_smoke.py "path\to\map.SC2Map" [game_seconds]

This starts a local game vs an Easy computer for a few game-seconds and prints
the result.  It is only a connectivity smoke test, not the full driver loop.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# Allow running from repo root.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from sc2.bot_ai import BotAI  # noqa: E402
from sc2.data import Difficulty, Race  # noqa: E402
from sc2.main import run_game  # noqa: E402
from sc2.maps import Map  # noqa: E402
from sc2.player import Bot, Computer  # noqa: E402


class IdleBot(BotAI):
    """Does nothing; used only to keep the game alive for a smoke test."""

    async def on_step(self, iteration: int) -> None:
        return


def main() -> None:
    if len(sys.argv) < 2:
        print("usage: python tools/driver_smoke.py <map.SC2Map> [game_seconds]")
        raise SystemExit(2)
    map_path = Path(sys.argv[1]).resolve()
    game_seconds = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    if not map_path.is_file():
        print(f"map not found: {map_path}")
        raise SystemExit(1)

    result = run_game(
        Map(map_path),
        [
            Bot(Race.Terran, IdleBot()),
            Computer(Race.Zerg, Difficulty.Easy),
        ],
        realtime=False,
        game_time_limit=game_seconds,
    )
    print(f"RESULT: {result}")


if __name__ == "__main__":
    main()
