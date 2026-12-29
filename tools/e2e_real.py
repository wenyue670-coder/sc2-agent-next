"""Formal real-machine E2E test using LivePipeline.

Structural assertions (unchanged):
1. real frames are received;
2. FlowRuntimeExecutor has state;
3. planner projection is produced;
4. map geometry is captured;
5. at least one Intent is submitted to SC2.

Semantic assertions (004 remediation, phase 2 - the point of this test):
6. every targeted Intent carries a real target: present, not (0, 0), inside the
   playable area;
7. the units an Intent named actually receive a matching order within a few frames,
   and that order's target is within SC2's snapping tolerance of what we asked for.

Pass ``--no-semantic`` to fall back to the old structural-only run.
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
    DEFAULT_TOLERANCE,
    DEFAULT_WINDOW_FRAMES,
    INTENT_ABILITY,
    IntentVerifier,
    playable_area_from_geometry,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=15)
    parser.add_argument("--strategy-ref", default="worker_move")
    parser.add_argument("--race", default="terran", choices=("terran", "protoss", "zerg"))
    parser.add_argument(
        "--map",
        dest="map_name",
        default="auto",
        help=(
            "map name or .SC2Map path. 'auto' picks the first map found under SC2/Maps, "
            "which may be a single-start campaign map: the spatial model needs at least "
            "two start locations, so pass a melee/ladder map explicitly when in doubt."
        ),
    )
    parser.add_argument("--target-region", default="main_base")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--window-frames", type=int, default=DEFAULT_WINDOW_FRAMES)
    parser.add_argument(
        "--no-semantic",
        action="store_true",
        help="only run the structural smoke assertions (pre-004 behaviour)",
    )
    args = parser.parse_args()
    game_seconds = args.game_seconds
    group_type_ref = {
        "terran": "terran/scv",
        "protoss": "protoss/probe",
        "zerg": "zerg/drone",
    }[args.race]
    config = LivePipelineConfig(
        game_seconds=game_seconds,
        map_name=args.map_name,
        race=args.race,
        strategy_ref=args.strategy_ref,
        group_type_ref=group_type_ref,
        group_min=1,
        group_target=4,
        group_max=4,
        target_region=args.target_region,
    )
    pipeline = LivePipeline(config=config)

    frames = 0
    intents_submitted = 0
    expected_abilities: set[str] = set()
    orders_changed = False
    verifier = IntentVerifier(tolerance=args.tolerance, window_frames=args.window_frames)

    def on_intents(intents) -> None:
        nonlocal intents_submitted
        intents_submitted += len(intents)
        for intent in intents:
            ability = INTENT_ABILITY.get(intent.kind)
            if ability:
                expected_abilities.add(ability)
        last = pipeline._last_enriched
        verifier.record(intents, frame=frames, game_time=last.game_time if last is not None else 0.0)

    pipeline.on_intents_submitted = on_intents

    # Wrap the sink so orders can be inspected after each frame.
    original_sink = pipeline.on_raw_state

    def sink(raw) -> None:
        nonlocal frames, orders_changed
        frames += 1
        if expected_abilities:
            for unit in raw.units:
                if unit.owner != 0:
                    continue
                abilities = {o.get("ability", "") for o in unit.orders}
                if abilities & expected_abilities:
                    orders_changed = True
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
    )
    pipeline.port = port

    print("Starting real E2E smoke...")
    port.start()
    verifier.finish()

    flow_seen = bool(pipeline.latest_flow["strategies"])
    projection_seen = pipeline.latest_projection is not None
    geometry_seen = port.map_geometry is not None
    geometry = port.map_geometry or {}
    enemy_starts = len(geometry.get("start_locations") or [])
    own_start = geometry.get("player_start_location")

    print(
        f"frames={frames} flow_seen={flow_seen} projection_seen={projection_seen} "
        f"geometry_seen={geometry_seen} own_start={own_start} enemy_starts={enemy_starts} "
        f"regions={len(pipeline._map_model.regions) if pipeline._map_model else 0} "
        f"intents_submitted={intents_submitted} orders_changed={orders_changed}"
    )
    print(f"semantics: {verifier.summary()}")
    assert frames > 0, "no real frames received"
    assert flow_seen, "FlowRuntimeExecutor did not evaluate real state"
    assert projection_seen, "planner did not produce projection from real state"
    assert geometry_seen, "real map geometry was not captured"
    # SC2 reports enemy starts in start_locations and our own start separately, so a 1v1
    # map yields exactly one enemy start. Both pieces are required to derive regions.
    assert own_start, "map geometry has no player_start_location; regions cannot be derived"
    assert enemy_starts >= 1, (
        f"map {config.map_name!r} reports no enemy start location; the live spatial model "
        "needs at least one (use a melee/ladder map, not a single-player campaign map)"
    )
    assert pipeline._map_model is not None, (
        "no live spatial model was built from the captured geometry: region atoms would "
        "have no data and targeted actions would produce no commands"
    )
    assert intents_submitted > 0, "no intents were submitted to SC2"
    assert orders_changed, "submitted intents did not result in matching unit orders"
    if not args.no_semantic:
        assert verifier.recorded > 0, "no Intent reached the semantic verifier"
        assert verifier.ok, "semantic assertions failed:\n" + verifier.failure_report()
        assert verifier.matched > 0, "no Intent was confirmed by a matching unit order"
    print("E2E REAL PASS")


if __name__ == "__main__":
    main()
