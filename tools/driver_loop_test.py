"""End-to-end real driver loop test.

Starts a finite local SC2 game (default 10 game seconds) in the main thread,
collects pushed RawGameState frames, then exits.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from driver import RealSc2GamePort  # noqa: E402


def main() -> None:
    frames: list[int] = []
    port = RealSc2GamePort(
        map_name="LadderMap",
        sink=lambda raw: frames.append(raw.seq),
        game_time_limit=10,
        realtime=False,
    )
    print("starting real driver loop (blocking, ~10 game seconds)...")
    try:
        port.start()
    except Exception as exc:
        print(f"ERROR during real driver loop: {type(exc).__name__}: {exc}")
        raise
    print(f"frames received: {len(frames)}; seqs: {frames[:10]}")
    port.stop()
    if not frames:
        raise SystemExit("no frames received")
    print("real driver loop OK")


if __name__ == "__main__":
    main()
