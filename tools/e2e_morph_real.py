"""Real-machine gas morph E2E using the shared harness."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from e2e_framework import E2EHarness  # noqa: E402

from game.events import Intent  # noqa: E402


class MorphE2E(E2EHarness):
    def __init__(self, game_seconds: int = 25) -> None:
        super().__init__(
            name="morph",
            game_seconds=game_seconds,
            race="zerg",
            debug_spawn_units=[("zerg/drone", 1, 1, "geyser")],
            debug_cheats=["all_resources"],
        )
        self.drone_ref: str | None = None
        self.geyser_ref: str | None = None
        self.morph_submitted = False
        self.morph_seen = False
        self.add_assertion("morph_submitted", lambda _: self.morph_submitted)
        self.add_assertion("morph_seen", lambda _: self.morph_seen)

    def on_frame(self, raw) -> None:
        drones = [u for u in raw.units if u.owner == 0 and u.type_ref == "zerg/drone"]
        geysers = [u for u in raw.units if u.owner == -1 and u.type_ref == "neutral/vespene_geyser"]

        if not self.morph_submitted and self.frames >= 5 and drones and geysers:
            geyser = geysers[0]
            drone = min(drones, key=lambda d: d.pos.distance(geyser.pos))
            dref = drone.unit_ref
            gref = geyser.unit_ref
            self.drone_ref = dref
            self.geyser_ref = gref
            self.submit(
                [
                    Intent(
                        kind="morph",
                        type_ref="zerg/extractor",
                        unit_refs=(dref,),
                        target=gref,
                        reason="e2e_morph",
                    )
                ]
            )
            self.morph_submitted = True

        if self.morph_submitted:
            for b in raw.buildings:
                if b.owner == 0 and b.type_ref == "zerg/extractor":
                    self.morph_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=25)
    args = parser.parse_args()
    MorphE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
