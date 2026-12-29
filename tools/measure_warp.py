"""Measure warp gate warp-in cooldowns on a real game (ADR-0036 data gap).

ProtossMechanics deliberately refuses to invent these: once warp gate research finishes
it emits a named model gap instead of a number, because a fabricated cooldown would look
authoritative while being wrong. This measures the real ones.

Warping cannot be observed passively - nothing in a normal match warps anything unless
told to - so this run is active:

  1. debug-spawn a pylon and a warp gate at our start location, with cheats for money,
     supply and tech so the measurement is of the COOLDOWN and not of being broke;
  2. keep issuing WARPGATETRAIN_<unit> at a spot beside the pylon (warp-in needs power);
  3. record when each new unit actually appears.

The gap between consecutive appearances is the cooldown, because the order is re-issued
continuously - the gate warps again the instant it is able to.

    python tools/measure_warp.py --unit zealot --seconds 220 --map AcropolisLE
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from driver import probe_environment

    os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from driver import RealSc2GamePort  # noqa: E402
from game import Point2  # noqa: E402
from game.events import Intent  # noqa: E402
from game.state import RawGameState  # noqa: E402

WARP_GATE = "protoss/warp_gate"
PYLON = "protoss/pylon"
# Warp-in ability names follow WARPGATETRAIN_<UNIT> in burnysc2.
WARP_ABILITY = {
    "zealot": "WARPGATETRAIN_ZEALOT",
    "stalker": "WARPGATETRAIN_STALKER",
    "sentry": "WARPGATETRAIN_SENTRY",
    # The adept breaks the naming pattern: burnysc2 has TRAINWARP_ADEPT, not
    # WARPGATETRAIN_ADEPT. Guessing the pattern cost a whole 260-second run, which the
    # apply-error reporting then explained in one line.
    "adept": "TRAINWARP_ADEPT",
    "high_templar": "WARPGATETRAIN_HIGHTEMPLAR",
    "dark_templar": "WARPGATETRAIN_DARKTEMPLAR",
}
UNIT_TYPE_REF = {
    "zealot": "protoss/zealot",
    "stalker": "protoss/stalker",
    "sentry": "protoss/sentry",
    "adept": "protoss/adept",
    "high_templar": "protoss/high_templar",
    "dark_templar": "protoss/dark_templar",
}
# Re-issue often: the point is that the gate warps the moment its cooldown ends, so the
# gaps we record are the cooldown rather than our polling interval.
REISSUE_SECONDS = 0.5
# A warped-in unit stands on the spot it arrived at and blocks the next warp there, and
# SC2 answers an invalid warp location with silence rather than an error - the first
# attempt at this measurement produced exactly one zealot and 374 ignored orders. So
# rotate around the pylon, inside its power radius (6.5), on a ring wide enough that a
# standing zealot does not cover the next slot.
WARP_OFFSETS = ((4.0, 0.0), (2.8, 2.8), (0.0, 4.0), (-2.8, 2.8), (-4.0, 0.0), (-2.8, -2.8), (0.0, -4.0), (2.8, -2.8))
# Anything of ours still standing this close to the pylon is occupying a warp slot.
CLEAR_RADIUS = 7.0
CLEAR_SECONDS = 3.0


class WarpRun:
    def __init__(self, unit: str) -> None:
        self.unit = unit
        self.ability = WARP_ABILITY[unit]
        self.type_ref = UNIT_TYPE_REF[unit]
        self.port: RealSc2GamePort | None = None
        self.frames = 0
        self.gate_ref: str | None = None
        self.pylon_centre: Point2 | None = None
        self.offset_index = 0
        self.last_issue = -999.0
        self.issues = 0
        self.seen_refs: set[str] = set()
        self.appearances: list[float] = []
        self.notes: list[str] = []
        self.last_player: tuple[int, int, int] | None = None  # minerals, supply_used, supply_cap
        self.live_max = 0
        self.live_last = 0
        self.supply_marks: list[tuple[float, int, int]] = []
        self.last_clear = -999.0

    def on_frame(self, raw: RawGameState) -> None:
        self.frames += 1
        player = raw.players.get(0) or next(iter(raw.players.values()), None)
        if player is not None:
            self.last_player = (player.minerals, player.supply_used, player.supply_cap)
            if self.frames % 200 == 0:
                self.supply_marks.append((raw.game_time, player.supply_used, player.supply_cap))
        live = sum(1 for u in raw.units if u.owner == 0 and u.type_ref == self.type_ref)
        self.live_last = live
        self.live_max = max(self.live_max, live)
        self._clear_the_pad(raw)

        if self.gate_ref is None:
            gates = [b for b in raw.buildings if b.owner == 0 and b.type_ref == WARP_GATE]
            pylons = [b for b in raw.buildings if b.owner == 0 and b.type_ref == PYLON]
            if gates and pylons:
                self.gate_ref = gates[0].building_ref
                self.pylon_centre = pylons[0].placement.center if pylons[0].placement else None
                self.notes.append(f"warp gate + pylon ready at t={raw.game_time:.1f}s")

        gate_ref = self.gate_ref
        centre = self.pylon_centre
        ready = gate_ref is not None and centre is not None
        if ready and gate_ref is not None and centre is not None and raw.game_time - self.last_issue >= REISSUE_SECONDS:
            dx, dy = WARP_OFFSETS[self.offset_index % len(WARP_OFFSETS)]
            warp_point = Point2(centre.x + dx, centre.y + dy)
            self._submit(
                [
                    Intent(
                        kind="use_ability",
                        unit_refs=(gate_ref,),
                        params={"ability": self.ability},
                        target=warp_point,
                        reason="measure_warp",
                    )
                ]
            )
            self.last_issue = raw.game_time
            self.issues += 1
            # Advance every attempt, not only on success. Both structures are debug-spawned
            # on the start location, so several ring slots are covered by the nexus, the
            # gate itself or probes; SC2 ignores a warp there in silence. Only advancing on
            # success meant the first blocked slot stopped the run for good - the previous
            # attempt warped three zealots and then sat idle for 275 seconds.
            self.offset_index += 1

        for u in raw.units:
            if u.owner == 0 and u.type_ref == self.type_ref and u.unit_ref not in self.seen_refs:
                self.seen_refs.add(u.unit_ref)
                self.appearances.append(raw.game_time)

    def _clear_the_pad(self, raw: RawGameState) -> None:
        """Walk finished units off the warp ring.

        Warping stopped dead after three units in every earlier attempt: they were all
        alive, resources and supply were free, and the ring slots were simply full - the
        nexus, the debug pylon, the debug gate and the arrivals themselves cover almost
        everything within a pylon's power radius of the start location. SC2 answers a
        blocked warp with silence, so this looked like a cooldown that never expired.
        """
        centre = self.pylon_centre
        if centre is None or raw.game_time - self.last_clear < CLEAR_SECONDS:
            return
        loiterers = [
            u
            for u in raw.units
            if u.owner == 0 and u.type_ref == self.type_ref and u.pos.distance(centre) < CLEAR_RADIUS
        ]
        if not loiterers:
            return
        self.last_clear = raw.game_time
        self._submit(
            [
                Intent(
                    kind="move",
                    unit_refs=tuple(u.unit_ref for u in loiterers),
                    target=Point2(centre.x + 18.0, centre.y),
                    reason="measure_warp_clear",
                )
            ]
        )

    def _submit(self, intents: list[Intent]) -> None:
        if self.port is None:
            raise RuntimeError("port not started")
        self.port.submit_intents(intents)

    def report(self) -> None:
        print(f"frames={self.frames} warp orders issued={self.issues}")
        for note in self.notes:
            print("  " + note)
        if self.port is not None and self.port.last_apply_errors:
            errors = self.port.last_apply_errors
            print(f"apply errors ({len(errors)}), last 3:")
            for err in errors[-3:]:
                print(f"  {err.get('kind')} -> {err.get('reason')}")
        if self.last_player is not None:
            minerals, used, cap = self.last_player
            # If warps stop early the cause is almost always resources or supply, not the
            # cooldown - so say which, instead of leaving a short sample unexplained.
            print(f"at end: minerals={minerals} supply={used}/{cap}")
        print(f"{self.unit} appearances: {len(self.appearances)}")
        print("appearance times: " + ", ".join(f"{t:.1f}" for t in self.appearances))
        print(f"live {self.unit}s: max={self.live_max} at_end={self.live_last}")
        print("supply timeline: " + ", ".join(f"{t:.0f}s={u}/{c}" for t, u, c in self.supply_marks))
        if len(self.appearances) < 3:
            raise SystemExit("fewer than 3 warp-ins observed; nothing reliable to report")
        # The first gap can include the walk-up to a ready gate, so report all of them and
        # let the median speak.
        gaps = [round(b - a, 2) for a, b in zip(self.appearances, self.appearances[1:], strict=False)]
        print(f"gaps (s): {gaps}")
        print(f"median warp-in cooldown: {statistics.median(gaps):.2f}s")
        print(f"min/max: {min(gaps):.2f} / {max(gaps):.2f}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--unit", default="zealot", choices=sorted(WARP_ABILITY))
    parser.add_argument("--seconds", type=int, default=220)
    parser.add_argument("--map", dest="map_name", default="AcropolisLE")
    args = parser.parse_args()

    run = WarpRun(args.unit)
    port = RealSc2GamePort(
        map_name=args.map_name,
        sink=run.on_frame,
        game_time_limit=args.seconds,
        race="protoss",
        realtime=False,
        debug_spawn_units=[(PYLON, 1, 1), (WARP_GATE, 1, 1)],
        # Money, supply and tech, so what we measure is the cooldown and nothing else.
        debug_cheats=["all_resources", "food", "tech_tree"],
    )
    run.port = port
    print(f"Measuring {args.unit} warp-in cooldown on {args.map_name} for {args.seconds}s...")
    port.start()
    run.report()


if __name__ == "__main__":
    main()
