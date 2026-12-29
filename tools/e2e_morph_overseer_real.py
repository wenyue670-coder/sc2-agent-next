"""Real-machine Overlord->Overseer morph E2E smoke test."""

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


class OverseerMorphE2E(E2EHarness):
    def __init__(self, game_seconds: int = 30) -> None:
        super().__init__(
            name="morph_overseer",
            game_seconds=game_seconds,
            race="zerg",
            debug_spawn_units=[("zerg/overlord", 1, 1), ("zerg/lair", 1, 1)],
            debug_cheats=["all_resources", "fast_build", "tech_tree"],
        )
        self.overlord_ref: str | None = None
        self.morph_submitted = False
        self.morph_seen = False
        self.add_assertion("morph_submitted", lambda _: self.morph_submitted)
        self.add_assertion("morph_seen", lambda _: self.morph_seen)

    def on_frame(self, raw) -> None:
        overlords = [u for u in raw.units if u.owner == 0 and u.type_ref == "zerg/overlord"]
        lairs = [
            b
            for b in raw.buildings
            if b.owner == 0 and b.type_ref == "zerg/lair" and b.progress is not None and b.progress >= 1.0
        ]
        if not self.morph_submitted and self.frames >= 5 and overlords and lairs:
            lair = lairs[0]
            lair_center = Point2(
                (lair.placement.tl.x + lair.placement.br.x + 1) / 2.0,
                (lair.placement.tl.y + lair.placement.br.y + 1) / 2.0,
            )
            overlord = min(overlords, key=lambda o: o.pos.distance(lair_center))
            oref = overlord.unit_ref
            self.overlord_ref = oref
            self.submit(
                [Intent(kind="morph", type_ref="zerg/overseer", unit_refs=(oref,), reason="e2e_morph_overseer")]
            )
            self.morph_submitted = True
        if self.morph_submitted and any(u.owner == 0 and "overseer" in u.type_ref.lower() for u in raw.units):
            self.morph_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=30)
    args = parser.parse_args()
    OverseerMorphE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
