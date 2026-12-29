"""Real-machine cancel-under-construction build E2E smoke test.

Spawns an SCV, starts a Supply Depot, then cancels the under-construction
building and verifies it disappears from the game state.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from e2e_framework import E2EHarness  # noqa: E402

from game import Point2  # noqa: E402
from game.events import Intent  # noqa: E402


class CancelBuildE2E(E2EHarness):
    def __init__(self, game_seconds: int = 25) -> None:
        super().__init__(
            name="cancel_build",
            game_seconds=game_seconds,
            debug_spawn_units=[("terran/scv", 1, 1)],
            debug_cheats=["all_resources"],
        )
        self.scv_ref: str | None = None
        self.building_ref: str | None = None
        self.build_submitted = False
        self.build_seen = False
        self.cancel_submitted = False
        self.cancel_seen = False
        self.candidates: list[Point2] = []
        self.candidate_index = 0
        self.add_assertion("frames_received", lambda _: self.frames > 0)
        self.add_assertion("build_seen", lambda _: self.build_seen)
        self.add_assertion("cancel_submitted", lambda _: self.cancel_submitted)
        self.add_assertion("cancel_seen", lambda _: self.cancel_seen)

    def on_frame(self, raw: Any) -> None:
        scvs = [u for u in raw.units if u.owner == 0 and u.type_ref == "terran/scv"]

        if not self.build_submitted and self.frames >= 5 and scvs:
            sref = scvs[0].unit_ref
            self.scv_ref = sref
            x = scvs[0].pos.x
            y = scvs[0].pos.y
            self.candidates = [
                Point2(x + 2.0, y),
                Point2(x - 2.0, y),
                Point2(x, y + 2.0),
                Point2(x, y - 2.0),
                Point2(x + 2.0, y + 2.0),
                Point2(x - 2.0, y - 2.0),
            ]
            self.submit(
                [
                    Intent(
                        kind="build",
                        type_ref="terran/supply_depot",
                        unit_refs=(sref,),
                        target=self.candidates[0],
                        reason="e2e_cancel_build",
                    )
                ]
            )
            self.build_submitted = True

        if (
            self.build_submitted
            and not self.build_seen
            and self.frames % 5 == 0
            and self.candidate_index + 1 < len(self.candidates)
            and self.scv_ref is not None
        ):
            self.candidate_index += 1
            sref = self.scv_ref
            self.submit(
                [
                    Intent(
                        kind="build",
                        type_ref="terran/supply_depot",
                        unit_refs=(sref,),
                        target=self.candidates[self.candidate_index],
                        reason="e2e_cancel_build",
                    )
                ]
            )

        if self.build_submitted and not self.cancel_submitted:
            for b in raw.buildings:
                if b.owner == 0 and b.type_ref == "terran/supply_depot" and b.progress is not None and b.progress < 1.0:
                    self.building_ref = b.building_ref
                    self.build_seen = True
                    break
            if self.build_seen and self.building_ref is not None:
                b_ref = self.building_ref
                self.submit([Intent(kind="cancel", unit_refs=(b_ref,), reason="e2e_cancel_build")])
                self.cancel_submitted = True

        if (
            self.cancel_submitted
            and self.building_ref is not None
            and not any(b.building_ref == self.building_ref for b in raw.buildings)
        ):
            self.cancel_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=25)
    args = parser.parse_args()
    CancelBuildE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
