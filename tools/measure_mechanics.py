"""Measure the numbers ADR-0036 admits it does not have.

ADR-0036 lists four data gaps and, correctly, refuses to guess them: the harvest rate
is a community order-of-magnitude figure, the larva model starts from zero because the
snapshot never carried a larva count, and warp gate timings are absent entirely.

This tool measures the first three on a real game instead of guessing. It gives no
orders: it starts a match, watches the passive economy, and reports. What it prints is
evidence to paste into ADR-0036 and, where warranted, into mechanics constants.

    python tools/measure_mechanics.py --race zerg --seconds 120
    python tools/measure_mechanics.py --race terran --seconds 120 --map AcropolisLE
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from driver import RealSc2GamePort  # noqa: E402
from game.state import RawGameState  # noqa: E402

# Workers spend the first seconds walking to the patches, so a rate measured from t=0
# is diluted by the walk. Skip the ramp-up rather than silently reporting a low number.
WARMUP_SECONDS = 25.0
WORKER_KINDS = {"terran/scv", "protoss/probe", "zerg/drone"}


@dataclass(slots=True)
class Sample:
    game_time: float
    minerals: int
    vespene: int
    collected_minerals: int
    collected_vespene: int
    workers: int
    larva: int
    bases: int
    supply_used: int
    types: tuple[tuple[str, int], ...]


def _collect(raw: RawGameState) -> Sample | None:
    player = raw.players.get(1) or next(iter(raw.players.values()), None)
    if player is None:
        return None
    # Own units carry owner == 0 in this driver's snapshots (see tools/e2e_real.py).
    workers = sum(1 for u in raw.units if u.owner == 0 and u.type_ref in WORKER_KINDS)
    # Larva has no catalog entry yet, so the driver reports it as unknown/larva.
    larva = sum(1 for u in raw.units if u.owner == 0 and u.type_ref.endswith("/larva"))
    bases = sum(
        1 for b in raw.buildings if b.owner == 0 and b.type_ref.endswith(("hatchery", "command_center", "nexus"))
    )
    counts: dict[str, int] = {}
    for unit in raw.units:
        if unit.owner == 0:
            counts[unit.type_ref] = counts.get(unit.type_ref, 0) + 1
    return Sample(
        raw.game_time,
        player.minerals,
        player.vespene,
        player.collected_minerals,
        player.collected_vespene,
        workers,
        larva,
        bases,
        player.supply_used,
        tuple(sorted(counts.items())),
    )


def _rate_by_worker_count(samples: list[Sample]) -> list[tuple[int, float, float]]:
    """Harvest rate grouped by how many workers were mining.

    This is the whole point of using collected_minerals: the per-worker rate is not a
    constant, it falls as patches saturate. One averaged number hides that, and the
    projection currently models it with a single constant (ADR-0036).
    """
    buckets: dict[int, list[tuple[float, int]]] = {}
    for sample in samples:
        if sample.game_time < WARMUP_SECONDS:
            continue
        buckets.setdefault(sample.workers, []).append((sample.game_time, sample.collected_minerals))
    rows: list[tuple[int, float, float]] = []
    for workers, points in sorted(buckets.items()):
        if len(points) < 2 or workers <= 0:
            continue
        points.sort()
        seconds = points[-1][0] - points[0][0]
        gained = float(points[-1][1] - points[0][1])
        if seconds < 5.0:
            continue  # too short a window to be worth reporting
        rows.append((workers, seconds, gained / seconds / workers))
    return rows


def _rate(samples: list[Sample], field: str) -> tuple[float, float, float]:
    """(total gained, seconds observed, per-worker-per-second) over the steady window."""
    steady = [s for s in samples if s.game_time >= WARMUP_SECONDS]
    if len(steady) < 2:
        return 0.0, 0.0, 0.0
    first, last = steady[0], steady[-1]
    seconds = last.game_time - first.game_time
    gained = float(getattr(last, field) - getattr(first, field))
    workers = statistics.mean(s.workers for s in steady) or 1.0
    if seconds <= 0:
        return gained, 0.0, 0.0
    return gained, seconds, gained / seconds / workers


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--race", default="zerg", choices=("terran", "protoss", "zerg"))
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--map", dest="map_name", default="AcropolisLE")
    parser.add_argument(
        "--macro",
        action="store_true",
        help=(
            "run the minimal auto-macro so the worker count grows. A match left alone keeps "
            "its 8 starting workers, i.e. one per patch, which only ever measures the "
            "unsaturated rate - and the projection constant models the saturated one."
        ),
    )
    args = parser.parse_args()

    samples: list[Sample] = []

    def record(raw: RawGameState) -> None:
        sample = _collect(raw)
        if sample is not None:
            samples.append(sample)

    sink = record
    if args.macro:
        from core.live_pipeline import LivePipeline, LivePipelineConfig

        group_type = {"terran": "terran/scv", "protoss": "protoss/probe", "zerg": "zerg/drone"}[args.race]
        pipeline = LivePipeline(
            config=LivePipelineConfig(
                game_seconds=args.seconds,
                map_name=args.map_name,
                race=args.race,
                group_type_ref=group_type,
                macro_enabled=True,
                macro_interval=2.0,
            )
        )
        pipeline_sink = pipeline.on_raw_state

        def sink_with_macro(raw: RawGameState) -> None:
            record(raw)
            pipeline_sink(raw)

        sink = sink_with_macro

    port = RealSc2GamePort(
        map_name=args.map_name,
        sink=sink,
        game_time_limit=args.seconds,
        race=args.race,
        realtime=False,
    )
    if args.macro:
        pipeline.port = port
    print(f"Measuring {args.race} economy on {args.map_name} for {args.seconds} game seconds...")
    port.start()

    if not samples:
        raise SystemExit("no frames captured; the game did not start")

    first = samples[0]
    minerals_gained, seconds, minerals_rate = _rate(samples, "minerals")
    vespene_gained, _, vespene_rate = _rate(samples, "vespene")

    steady = [s for s in samples if s.game_time >= WARMUP_SECONDS]
    worker_counts = [s.workers for s in steady] or [0]
    print(f"frames={len(samples)} game_time={samples[-1].game_time:.1f}s")
    print(f"start: workers={first.workers} minerals={first.minerals} larva={first.larva} bases={first.bases}")
    print(f"steady window: {seconds:.1f}s after {WARMUP_SECONDS:.0f}s warm-up")
    print(
        f"workers over window: min={min(worker_counts)} max={max(worker_counts)} "
        f"median={statistics.median(worker_counts):.0f}"
    )
    print(f"total mineral rate: {minerals_gained / seconds if seconds else 0:.3f} per second (all workers)")
    print(f"minerals: +{minerals_gained:.0f} -> {minerals_rate:.3f} per worker per second")
    collected = samples[-1].collected_minerals - first.collected_minerals
    print(f"collected_minerals over the run: +{collected} (income only, unaffected by spending)")
    rows = _rate_by_worker_count(samples)
    if rows:
        print("harvest rate by worker count (from collected_minerals):")
        for workers, window, rate in rows:
            print(f"  workers={workers:3d}  window={window:6.1f}s  {rate:.3f} minerals/worker/second")
    else:
        print("harvest rate by worker count: not enough steady samples")
    if vespene_gained > 0:
        print(f"vespene:  +{vespene_gained:.0f} -> {vespene_rate:.3f} per worker per second")
    else:
        print("vespene:  +0 (no gas building; nothing to measure)")

    mid = samples[len(samples) // 2]
    print(f"mid-game sample: t={mid.game_time:.0f}s workers={mid.workers} larva={mid.larva} bases={mid.bases}")
    print(f"supply_used at start={first.supply_used} mid={mid.supply_used}")
    print(f"own unit types at t={mid.game_time:.0f}s: {dict(mid.types)}")

    if args.race == "zerg":
        larva_counts = [s.larva for s in samples]
        print(f"larva at first frame: {first.larva}")
        print(f"larva min/max over the run: {min(larva_counts)}/{max(larva_counts)}")
        # Larva regenerate to a cap; the interval shows up as the time between increases
        # while below the cap.
        rises: list[float] = []
        previous = samples[0]
        for sample in samples[1:]:
            if sample.larva > previous.larva:
                rises.append(sample.game_time)
            previous = sample
        if len(rises) >= 2:
            gaps = [b - a for a, b in zip(rises, rises[1:], strict=False) if b > a]
            if gaps:
                print(f"larva spawn gaps (s): {[round(g, 1) for g in gaps][:12]}")
                print(f"median larva spawn interval: {statistics.median(gaps):.1f}s per hatchery")
        else:
            print("larva never increased during the run (already at cap, or none observed)")


if __name__ == "__main__":
    main()
