"""Real-machine worker-rush target scenario (004 remediation, phase 2).

The generic smoke test cannot prove that an attack goes to the RIGHT place, because on a
fresh map there is nothing to attack yet.  This scenario spawns hostile units we can see,
then asserts the worker-rush ATTACK Intent aims at where those units actually are - the
assertion that would have caught the (0, 0) target bug.

Usage:
    python main.py e2e-worker-rush 20 --race terran
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from core.live_pipeline import LivePipeline, LivePipelineConfig  # noqa: E402
from driver import RealSc2GamePort  # noqa: E402
from tools.e2e_semantics import (  # noqa: E402
    IntentVerifier,
    playable_area_from_geometry,
)

WORKER_BY_RACE = {"terran": "terran/scv", "protoss": "protoss/probe", "zerg": "zerg/drone"}
ENEMY_PLAYER_ID = 2  # our bot is player 1, the built-in Computer is player 2


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=20)
    parser.add_argument("--race", default="terran", choices=("terran", "protoss", "zerg"))
    parser.add_argument(
        "--map",
        dest="map_name",
        default="auto",
        help="map name or .SC2Map path; use a melee/ladder map (>= 2 start locations)",
    )
    parser.add_argument("--enemy-count", type=int, default=4)
    parser.add_argument("--tolerance", type=float, default=3.0)
    args = parser.parse_args()

    config = LivePipelineConfig(
        game_seconds=args.game_seconds,
        map_name=args.map_name,
        race=args.race,
        strategy_ref="worker_rush",
        group_type_ref=WORKER_BY_RACE[args.race],
        group_min=1,
        group_target=4,
        group_max=4,
    )
    pipeline = LivePipeline(config=config)

    frames = 0
    verifier = IntentVerifier(tolerance=args.tolerance)
    enemy_centroid: tuple[float, float] | None = None
    checked: list[tuple[float, float, float]] = []  # (distance, target_x, target_y)

    def on_intents(intents) -> None:
        last = pipeline._last_enriched
        verifier.record(intents, frame=frames, game_time=last.game_time if last is not None else 0.0)
        if enemy_centroid is None:
            return
        for intent in intents:
            if intent.kind != "attack" or intent.target is None:
                continue
            target = intent.target
            dx = float(target.x) - enemy_centroid[0]
            dy = float(target.y) - enemy_centroid[1]
            checked.append(((dx * dx + dy * dy) ** 0.5, float(target.x), float(target.y)))

    pipeline.on_intents_submitted = on_intents
    original_sink = pipeline.on_raw_state

    def sink(raw) -> None:
        nonlocal frames, enemy_centroid
        frames += 1
        hostiles = [u.pos for u in raw.units if u.owner not in (0, -1)]
        if hostiles:
            enemy_centroid = (
                sum(p.x for p in hostiles) / len(hostiles),
                sum(p.y for p in hostiles) / len(hostiles),
            )
        if verifier.area is None:
            verifier.area = playable_area_from_geometry(port.map_geometry)
        verifier.observe(raw.units, frame=frames)
        original_sink(raw)

    port = RealSc2GamePort(
        map_name=config.map_name,
        sink=sink,
        game_time_limit=config.game_seconds,
        race=config.race,
        realtime=False,
        # Hostiles right on top of our base: guaranteed visible, so enemy_center has data.
        debug_spawn_units=[("zerg/zergling", args.enemy_count, ENEMY_PLAYER_ID)],
    )
    pipeline.port = port

    print("Starting real worker-rush target E2E...")
    port.start()
    verifier.finish()

    print(f"frames={frames} enemy_centroid={enemy_centroid} attack_targets_checked={len(checked)}")
    print(f"semantics: {verifier.summary()}")
    if checked:
        best = min(checked, key=lambda item: item[0])
        print(f"closest attack target=({best[1]:.1f}, {best[2]:.1f}) distance={best[0]:.2f}")

    assert frames > 0, "no real frames received"
    assert enemy_centroid is not None, "debug-spawned hostiles were never visible"
    assert verifier.recorded > 0, "worker_rush submitted no Intent"
    assert verifier.ok, "semantic assertions failed:\n" + verifier.failure_report()
    assert checked, "worker_rush produced no ATTACK Intent while hostiles were visible"
    closest = min(item[0] for item in checked)
    assert closest <= args.tolerance, (
        f"ATTACK target is {closest:.2f} away from the visible hostiles "
        f"(tolerance {args.tolerance}); it must aim at the enemy, not at a default point"
    )
    print("E2E WORKER-RUSH TARGET PASS")


if __name__ == "__main__":
    main()
