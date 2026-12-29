"""Real-machine research E2E smoke test.

Spawns a Zerg Spawning Pool and researches Zergling Metabolic Boost,
verifying the research order appears in the building queue or the upgrade
appears in the player's upgrade list.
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

from game.events import Intent  # noqa: E402


class ResearchE2E(E2EHarness):
    def __init__(self, game_seconds: int = 25) -> None:
        super().__init__(
            name="research",
            game_seconds=game_seconds,
            race="zerg",
            debug_spawn_units=[("zerg/spawning_pool", 1, 1)],
            debug_cheats=["all_resources", "fast_build"],
        )
        self.research_submitted = False
        self.research_seen = False
        self.pool_ref: str | None = None
        self.add_assertion("frames_received", lambda _: self.frames > 0)
        self.add_assertion("research_submitted", lambda _: self.research_submitted)
        self.add_assertion("research_seen", lambda _: self.research_seen)

    def on_frame(self, raw: Any) -> None:
        pools = [b for b in raw.buildings if b.owner == 0 and b.type_ref == "zerg/spawning_pool"]

        if not self.research_submitted and self.frames >= 5 and pools:
            pref = pools[0].building_ref
            self.pool_ref = pref
            self.submit(
                [
                    Intent(
                        kind="research",
                        type_ref="zerg/metabolic_boost",
                        unit_refs=(pref,),
                        reason="e2e_research",
                    )
                ]
            )
            self.research_submitted = True

        if self.research_submitted:
            for b in raw.buildings:
                if self.pool_ref is not None and b.building_ref == self.pool_ref:
                    queue = b.production.get("queue", [])
                    if any("RESEARCH" in (o if isinstance(o, str) else o.get("ability", "")) for o in queue):
                        self.research_seen = True
            if any("ZERGLINGMOVEMENTSPEED" in u for u in raw.upgrades):
                self.research_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=25)
    args = parser.parse_args()
    ResearchE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
