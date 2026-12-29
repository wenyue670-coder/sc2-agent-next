"""Capture real game snapshots to use as test fixtures.

The auto-macro supply bug survived a green suite because every fixture in test_macro.py
built workers with no orders - permanently idle, the one state a real worker is never in.
Synthetic fixtures encode what the author already believes; real ones do not.

This dumps a thinned series of live snapshots (map layers stripped - they are 200x200
grids and no decision function under test reads them) into tests/fixtures/real_snapshots/.

    python tools/dump_snapshots.py --seconds 420 --race terran --macro --every 40
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from core.live_pipeline import LivePipeline, LivePipelineConfig  # noqa: E402
from driver import RealSc2GamePort  # noqa: E402
from game.state import RawGameState  # noqa: E402
from view.state_payload import raw_state_to_payload  # noqa: E402

OUT_DIR = ROOT / "tests" / "fixtures" / "real_snapshots"


def _thin(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop the map layers: two 200x200 int grids per frame, read by no decision function."""
    payload.pop("map_layers", None)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=420)
    parser.add_argument("--race", default="terran", choices=("terran", "protoss", "zerg"))
    parser.add_argument("--map", dest="map_name", default="AcropolisLE")
    parser.add_argument("--every", type=float, default=40.0, help="game seconds between kept snapshots")
    parser.add_argument("--macro", action="store_true")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    kept: list[dict[str, Any]] = []
    last_kept = [-999.0]

    pipeline = LivePipeline(
        config=LivePipelineConfig(
            game_seconds=args.seconds,
            map_name=args.map_name,
            race=args.race,
            macro_enabled=args.macro,
            macro_interval=2.0,
        )
    )
    pipeline_sink = pipeline.on_raw_state

    def sink(raw: RawGameState) -> None:
        pipeline_sink(raw)
        if raw.game_time - last_kept[0] >= args.every:
            last_kept[0] = raw.game_time
            kept.append(_thin(raw_state_to_payload(raw)))

    port = RealSc2GamePort(
        map_name=args.map_name,
        sink=sink,
        game_time_limit=args.seconds,
        race=args.race,
        realtime=False,
    )
    pipeline.port = port
    print(f"capturing {args.race} snapshots every {args.every}s for {args.seconds}s...")
    port.start()

    out = OUT_DIR / f"{args.race}_macro.json" if args.macro else OUT_DIR / f"{args.race}.json"
    out.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
    times = [round(float(k.get("game_time", 0)), 1) for k in kept]
    print(f"wrote {len(kept)} snapshots to {out.relative_to(ROOT).as_posix()} ({out.stat().st_size // 1024} KB)")
    print(f"game_time: {times}")


if __name__ == "__main__":
    main()
