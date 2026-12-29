"""Real-machine non-gas morph E2E smoke test.

Builds a real Baneling Nest with a Drone, trains a real Zergling from the
starting Hatchery, then morphs it into a Baneling. This uses only real units.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from e2e_framework import E2EHarness  # noqa: E402

from game import Point2  # noqa: E402
from game.events import Intent  # noqa: E402


class NonGasMorphE2E(E2EHarness):
    def __init__(self, game_seconds: int = 60) -> None:
        super().__init__(
            name="morph_nongas",
            game_seconds=game_seconds,
            race="zerg",
            debug_cheats=["all_resources", "fast_build", "tech_tree"],
        )
        self.drone_ref: str | None = None
        self.hatchery_ref: str | None = None
        self.zergling_ref: str | None = None
        self.build_submitted = False
        self.nest_seen = False
        self.train_submitted = False
        self.train_seen = False
        self.train_seen_frame = 0
        self.stop_sent = False
        self.morph_submitted = False
        self.morph_seen = False
        self.candidates: list[Point2] = []
        self.candidate_index = 0
        self.add_assertion("build_submitted", lambda _: self.build_submitted)
        self.add_assertion("nest_seen", lambda _: self.nest_seen)
        self.add_assertion("train_submitted", lambda _: self.train_submitted)
        self.add_assertion("train_seen", lambda _: self.train_seen)
        self.add_assertion("morph_submitted", lambda _: self.morph_submitted)
        self.add_assertion("morph_seen", lambda _: self.morph_seen)

    def on_frame(self, raw) -> None:
        drones = [u for u in raw.units if u.owner == 0 and u.type_ref == "zerg/drone"]
        zerglings = [u for u in raw.units if u.owner == 0 and u.type_ref == "zerg/zergling"]
        hatcheries = [b for b in raw.buildings if b.owner == 0 and b.type_ref == "zerg/hatchery"]

        if not self.build_submitted and self.frames >= 5 and drones:
            dref = drones[0].unit_ref
            self.drone_ref = dref
            x = drones[0].pos.x
            y = drones[0].pos.y
            self.candidates = [
                Point2(x + 3.0, y),
                Point2(x - 3.0, y),
                Point2(x, y + 3.0),
                Point2(x, y - 3.0),
                Point2(x + 3.0, y + 3.0),
                Point2(x - 3.0, y - 3.0),
            ]
            self.submit(
                [
                    Intent(
                        kind="build",
                        type_ref="zerg/baneling_nest",
                        unit_refs=(dref,),
                        target=self.candidates[0],
                        reason="e2e_morph_nongas_build",
                    )
                ]
            )
            self.build_submitted = True

        if (
            self.build_submitted
            and not self.nest_seen
            and self.frames % 5 == 0
            and self.drone_ref is not None
            and self.candidate_index + 1 < len(self.candidates)
        ):
            self.candidate_index += 1
            self.submit(
                [
                    Intent(
                        kind="build",
                        type_ref="zerg/baneling_nest",
                        unit_refs=(self.drone_ref,),
                        target=self.candidates[self.candidate_index],
                        reason="e2e_morph_nongas_build",
                    )
                ]
            )

        if self.build_submitted and not self.nest_seen:
            for b in raw.buildings:
                if b.owner == 0 and b.type_ref == "zerg/baneling_nest" and b.progress is not None and b.progress >= 1.0:
                    self.nest_seen = True
                    break

        if self.nest_seen and not self.train_submitted and hatcheries:
            href = hatcheries[0].building_ref
            self.hatchery_ref = href
            self.submit(
                [Intent(kind="train", type_ref="zerg/zergling", unit_refs=(href,), reason="e2e_morph_nongas_train")]
            )
            self.train_submitted = True

        if self.train_submitted and not self.train_seen and zerglings:
            self.train_seen = True
            self.train_seen_frame = self.frames
            self.zergling_ref = zerglings[0].unit_ref

        if (
            self.train_seen
            and not self.stop_sent
            and self.zergling_ref is not None
            and self.frames - self.train_seen_frame >= 5
        ):
            self.submit([Intent(kind="stop", unit_refs=(self.zergling_ref,), reason="e2e_morph_nongas_stop")])
            self.stop_sent = True

        if self.stop_sent and not self.morph_submitted and self.zergling_ref is not None:
            zerg = next((u for u in raw.units if u.unit_ref == self.zergling_ref), None)
            if zerg is not None and not any(o.get("ability", "") == "MOVE" for o in zerg.orders):
                self.submit(
                    [
                        Intent(
                            kind="morph",
                            type_ref="zerg/baneling",
                            unit_refs=(self.zergling_ref,),
                            reason="e2e_morph_nongas",
                        )
                    ]
                )
                self.morph_submitted = True

        if self.morph_submitted and any(u.owner == 0 and "baneling" in u.type_ref.lower() for u in raw.units):
            self.morph_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=60)
    args = parser.parse_args()
    NonGasMorphE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
