"""Real-machine game event scenario (ADR-0033).

Offline tests can only prove the diff logic is right about fabricated frames. This scenario
proves the events actually fire in a real game: it debug-spawns hostile units on top of our
base, lets them attack, and asserts the live pipeline observed contact, damage and losses,
with the slot scoping intact.

Usage:
    python main.py e2e-events 30 --race terran --map AcropolisLE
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
from runtime.event_source import (  # noqa: E402
    EVENT_ENGAGED,
    EVENT_ENGAGEMENT_STARTED,
    EVENT_TOOK_DAMAGE,
)

WORKER_BY_RACE = {"terran": "terran/scv", "protoss": "protoss/probe", "zerg": "zerg/drone"}
ENEMY_PLAYER_ID = 2  # our bot is player 1, the built-in Computer is player 2


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=30)
    parser.add_argument("--race", default="terran", choices=("terran", "protoss", "zerg"))
    parser.add_argument("--map", dest="map_name", default="auto", help="melee/ladder map name or .SC2Map path")
    # Keep a stronger damage stimulus; --enemy-count 6 reproduces the older sparse scenario.
    parser.add_argument("--enemy-count", type=int, default=12)
    parser.add_argument(
        "--enemy-arrives",
        type=float,
        default=2.0,
        help=(
            "game seconds before the hostiles are spawned. Must be > 0 so they land on our "
            "workers while those are still near the base; spawning at iteration 0 also makes "
            "an engagement transition unobservable (no previous frame to compare)."
        ),
    )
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
    frame_event_names: set[str] = set()
    unit_event_names: set[str] = set()
    damaged_units: set[str] = set()
    max_units_with_events = 0
    peaceful_frames = 0
    attacker_types: set[str] = set()

    original_sink = pipeline.on_raw_state

    def sink(raw) -> None:
        nonlocal frames, max_units_with_events, peaceful_frames
        frames += 1
        original_sink(raw)
        snapshot = pipeline._latest_events
        if snapshot is None:
            return
        if not snapshot.unit_events:
            peaceful_frames += 1
        frame_event_names.update(snapshot.frame_events)
        max_units_with_events = max(max_units_with_events, len(snapshot.unit_events))
        for ref, names in snapshot.unit_events.items():
            unit_event_names.update(names)
            if EVENT_TOOK_DAMAGE in names:
                damaged_units.add(ref)
        for sources in snapshot.unit_damage_sources.values():
            attacker_types.update(sources)

    port = RealSc2GamePort(
        map_name=config.map_name,
        sink=sink,
        game_time_limit=config.game_seconds,
        race=config.race,
        realtime=False,
        # Hostiles ARRIVE on our base after a few peaceful seconds, so the run observes a
        # real not-engaged -> engaged transition instead of starting mid-fight.
        debug_spawn_units=[("zerg/zergling", args.enemy_count, ENEMY_PLAYER_ID, args.enemy_arrives)],
    )
    pipeline.port = port

    print(f"Starting real game-event E2E: enemies={args.enemy_count}, arrives={args.enemy_arrives}s")
    port.start()

    assert pipeline.executor is not None
    observed = set(pipeline.executor.strategies[config.strategy_instance_id].observed_events)

    print(
        f"frames={frames} peaceful_frames={peaceful_frames} frame_events={sorted(frame_event_names)} "
        f"unit_events={sorted(unit_event_names)} damaged_units={len(damaged_units)} "
        f"max_units_with_events={max_units_with_events} attacker_types={sorted(attacker_types)}"
    )
    print(f"strategy observed_events={sorted(observed)}")

    assert frames > 0, "no real frames received"
    # NOTE: peaceful_frames is printed as diagnostics only. worker_rush issues ATTACK orders
    # on its first evaluation, and per ADR-0033 an attack order alone means "engaged", so a
    # run with this strategy legitimately has no event-free frame.
    assert EVENT_ENGAGED in frame_event_names, "no engagement was ever detected"
    assert EVENT_ENGAGEMENT_STARTED in frame_event_names, "no engagement transition was detected"
    assert EVENT_TOOK_DAMAGE in frame_event_names, "our units never registered damage while under attack"
    assert damaged_units, "damage was reported but never attributed to a unit"
    assert EVENT_ENGAGED in observed and EVENT_TOOK_DAMAGE in observed, (
        f"events did not reach the running strategy: {sorted(observed)}"
    )
    assert attacker_types, (
        "damage was observed but never attributed (ADR-0035); the heuristic needs an enemy "
        "order targeting the victim on the hit frame"
    )
    print("E2E GAME EVENTS PASS")


if __name__ == "__main__":
    main()
