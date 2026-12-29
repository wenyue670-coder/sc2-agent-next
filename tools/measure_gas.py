"""Measure the vespene harvest rate on a real game (ADR-0036 data gap).

The economy measurement in measure_mechanics.py never touched gas: no run built a gas
building, so VESPENE_PER_WORKER_PER_SECOND stayed a community estimate while the mineral
rate got corrected by a factor of 1.3. This closes that asymmetry.

Sequence, all through the normal driver command path so nothing here is special-cased:

  1. debug-spawn one SCV at a geyser;
  2. tell it to build a refinery on that geyser (a verified 'build' command);
  3. once the refinery is finished, send N workers into it with HARVEST_GATHER;
  4. read collected_vespene, which is income only and therefore immune to spending.

    python tools/measure_gas.py --seconds 200 --workers 3 --map AcropolisLE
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

from driver import RealSc2GamePort  # noqa: E402
from game.events import Intent  # noqa: E402
from game.state import RawGameState  # noqa: E402

REFINERY = "terran/refinery"
REFINERY_MINERALS = 75
WORKER = "terran/scv"
# The builder can be interrupted or the placement refused; one fire-and-forget order
# would leave the whole run silently measuring nothing.
BUILD_RETRY_SECONDS = 8.0
# Only used to re-order workers that have gone idle; never to interrupt one that is
# already mining (see the comment at the call site).
GATHER_RETRY_SECONDS = 10.0
# Gas only starts flowing once workers have walked in and completed a trip, so the first
# seconds after the order are ramp-up and must not be averaged into the rate.
GAS_WARMUP_SECONDS = 20.0


class GasRun:
    def __init__(self, workers: int) -> None:
        self.worker_count = workers
        self.port: RealSc2GamePort | None = None
        self.build_attempts = 0
        self.last_build_attempt = -999.0
        self.gather_sent_at: float | None = None
        self.last_gather_order = -999.0
        self.chosen_refs: set[str] = set()
        self.chosen_orders: dict[str, int] = {}
        self.assigned_seen: list[int] = []
        self.ideal = -1
        self.base_distance = -1.0
        self.refinery_ref: str | None = None
        self.samples: list[tuple[float, int]] = []  # (game_time, collected_vespene)
        self.frames = 0
        self.notes: list[str] = []

    def on_frame(self, raw: RawGameState) -> None:
        self.frames += 1
        player = raw.players.get(0) or next(iter(raw.players.values()), None)
        if player is None:
            return

        scvs = [u for u in raw.units if u.owner == 0 and u.type_ref == WORKER]
        geysers = [u for u in raw.units if u.owner == -1 and u.type_ref == "neutral/vespene_geyser"]

        # 1-2. build the refinery on the geyser the SCV was spawned at.
        #
        # A terran match opens with 50 minerals and a refinery costs 75, so ordering it on
        # the first frames just gets the order refused. Wait for the money, and retry: the
        # builder can be interrupted, and a single fire-and-forget order would leave the
        # whole run measuring nothing.
        affordable = player.minerals >= REFINERY_MINERALS
        due_retry = raw.game_time - self.last_build_attempt >= BUILD_RETRY_SECONDS
        if self.refinery_ref is None and affordable and due_retry and self.frames >= 5 and scvs and geysers:
            # The NEAREST geyser to our town hall, not an arbitrary one. vespene_geyser is
            # every geyser on the map, so geysers[0] can sit at a far expansion - and then
            # the walk, not the harvest rate, is what gets measured.
            halls = [b for b in raw.buildings if b.owner == 0 and b.type_ref.endswith("command_center")]
            hall_centre = halls[0].placement.center if halls and halls[0].placement else None
            if hall_centre is not None:
                geyser = min(geysers, key=lambda g: g.pos.distance(hall_centre))
                self.base_distance = geyser.pos.distance(hall_centre)
            else:
                geyser = geysers[0]
            builder = min(scvs, key=lambda u: u.pos.distance(geyser.pos))
            self._submit(
                [
                    Intent(
                        kind="build",
                        unit_refs=(builder.unit_ref,),
                        type_ref=REFINERY,
                        target=geyser.unit_ref,
                        reason="measure_gas",
                    )
                ]
            )
            self.last_build_attempt = raw.game_time
            self.build_attempts += 1
            if self.build_attempts == 1:
                self.notes.append(f"build ordered at t={raw.game_time:.1f}s (minerals={player.minerals})")

        # 3. once it is finished, send workers in.
        if self.refinery_ref is None:
            for b in raw.buildings:
                if b.owner == 0 and b.type_ref == REFINERY and (b.progress or 0.0) >= 1.0:
                    self.refinery_ref = b.building_ref
                    self.notes.append(f"refinery ready at t={raw.game_time:.1f}s")
                    break

        # Re-issuing to a worker that is already mining CANCELS its return trip, so it
        # shuttles forever and delivers almost nothing: an early version of this tool
        # re-ordered every 15s and measured 0.015/worker/s, which was the retry logic
        # rather than the game. Only ever (re)order workers that are doing nothing.
        idle_chosen = [u for u in scvs if u.unit_ref in self.chosen_refs and not u.orders]
        needs_order = not self.chosen_refs or idle_chosen
        if (
            self.refinery_ref is not None
            and scvs
            and needs_order
            and raw.game_time - self.last_gather_order >= GATHER_RETRY_SECONDS
        ):
            # Nearest workers, not the first three in the list: the refinery can be at the
            # natural while the list starts at the main, and a long walk would be measured
            # as a slow harvest rate.
            refinery = next((b for b in raw.buildings if b.building_ref == self.refinery_ref), None)
            anchor = refinery.placement.center if refinery is not None and refinery.placement else None
            chosen = (
                sorted(scvs, key=lambda u: u.pos.distance(anchor))[: self.worker_count]
                if anchor is not None
                else scvs[: self.worker_count]
            )
            self.chosen_refs = {u.unit_ref for u in chosen}
            self._submit(
                [
                    Intent(
                        kind="use_ability",
                        unit_refs=(u.unit_ref,),
                        params={"ability": "HARVEST_GATHER"},
                        target=self.refinery_ref,
                        reason="measure_gas",
                    )
                    for u in chosen
                ]
            )
            self.last_gather_order = raw.game_time
            if self.gather_sent_at is None:
                self.gather_sent_at = raw.game_time
                self.notes.append(f"{len(chosen)} workers sent to gas at t={raw.game_time:.1f}s")

        # What are those workers actually doing? A rate that looks wrong is usually a
        # worker that went back to minerals, and orders are the only way to see it.
        for u in raw.units:
            if u.unit_ref in self.chosen_refs:
                for order in u.orders:
                    ability = str(order.get("ability", ""))
                    if ability:
                        self.chosen_orders[ability] = self.chosen_orders.get(ability, 0) + 1

        # 4. sample income once the workers were told to mine, and record how many workers
        # SC2 says are actually inside the refinery. Without that the rate is
        # uninterpretable: a low number could be slow harvesting or an empty building, and
        # the earlier attempt had no way to tell those apart (ADR-0036).
        if self.gather_sent_at is not None:
            self.samples.append((raw.game_time, player.collected_vespene))
            refinery = next((b for b in raw.buildings if b.building_ref == self.refinery_ref), None)
            if refinery is not None:
                self.assigned_seen.append(refinery.assigned_harvesters)
                self.ideal = refinery.ideal_harvesters

    def _submit(self, intents: list[Intent]) -> None:
        if self.port is None:
            raise RuntimeError("port not started")
        self.port.submit_intents(intents)

    def report(self) -> None:
        print(f"frames={self.frames} build_attempts={self.build_attempts} refinery_to_base={self.base_distance:.1f}")
        for note in self.notes:
            print("  " + note)
        if self.port is not None and self.port.last_apply_errors:
            errors = self.port.last_apply_errors
            print(f"apply errors ({len(errors)}), last 3:")
            for err in errors[-3:]:
                print(f"  {err.get('kind')} -> {err.get('reason')}")
        if self.gather_sent_at is None:
            raise SystemExit("workers were never sent to gas; nothing measured")
        steady = [(t, v) for t, v in self.samples if t >= self.gather_sent_at + GAS_WARMUP_SECONDS]
        if len(steady) < 2:
            raise SystemExit("not enough steady samples; run for longer")
        seconds = steady[-1][0] - steady[0][0]
        gained = float(steady[-1][1] - steady[0][1])
        print(f"steady window: {seconds:.1f}s after a {GAS_WARMUP_SECONDS:.0f}s ramp-up")
        print(f"collected_vespene: +{gained:.0f}")
        if gained <= 0:
            raise SystemExit("no vespene was collected: the workers never entered the refinery")
        print(f"total gas rate: {gained / seconds:.3f} per second")
        print(f"per worker:     {gained / seconds / self.worker_count:.3f} vespene/worker/second")
        if self.assigned_seen:
            assigned_steady = self.assigned_seen[len(self.assigned_seen) // 4 :]
            avg = sum(assigned_steady) / len(assigned_steady)
            print(f"assigned harvesters: avg={avg:.2f} max={max(self.assigned_seen)} ideal={self.ideal}")  # noqa: E501
            if avg > 0:
                print(f"per ACTUAL harvester: {gained / seconds / avg:.3f} vespene/worker/second")
        else:
            print("assigned harvesters: not reported")
        print(f"orders seen on the chosen workers: {self.chosen_orders}")
        marks = [steady[i] for i in range(0, len(steady), max(1, len(steady) // 8))]
        print("vespene timeline: " + ", ".join(f"{t:.0f}s={v}" for t, v in marks))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=200)
    parser.add_argument("--workers", type=int, default=3, help="how many SCVs to put on gas")
    parser.add_argument("--map", dest="map_name", default="AcropolisLE")
    args = parser.parse_args()

    run = GasRun(args.workers)
    port = RealSc2GamePort(
        map_name=args.map_name,
        sink=run.on_frame,
        game_time_limit=args.seconds,
        race="terran",
        realtime=False,
        # An SCV standing on the geyser, so the build order has a builder in place.
        debug_spawn_units=[(WORKER, 1, 1, "geyser")],
    )
    run.port = port
    print(f"Measuring vespene with {args.workers} workers on {args.map_name} for {args.seconds}s...")
    port.start()
    run.report()


if __name__ == "__main__":
    main()
