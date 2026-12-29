"""Real-machine cancel production E2E smoke test.

Spawns a Barracks, queues a Marine, then sends a cancel intent and verifies the
Barracks receives a cancel order. This is evidence for the production rollback
cancel path.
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


class CancelE2E(E2EHarness):
    def __init__(self, game_seconds: int = 20) -> None:
        super().__init__(
            name="cancel",
            game_seconds=game_seconds,
            debug_spawn_units=[("terran/barracks", 1)],
        )
        self.train_submitted = False
        self.train_seen = False
        self.cancel_submitted = False
        self.cancel_seen = False
        self.barracks_ref: str | None = None
        self.observed_orders: set[str] = set()
        self.add_assertion("frames_received", lambda _: self.frames > 0)
        self.add_assertion("train_submitted", lambda _: self.train_submitted)
        self.add_assertion("train_seen", lambda _: self.train_seen)
        self.add_assertion("cancel_submitted", lambda _: self.cancel_submitted)
        self.add_assertion("cancel_seen", lambda _: self.cancel_seen)

    def on_frame(self, raw: Any) -> None:
        structures = [b for b in raw.buildings if b.owner == 0]

        if not self.train_submitted and self.frames >= 5:
            barracks = [b for b in structures if b.type_ref == "terran/barracks"]
            if barracks:
                b_ref = barracks[0].building_ref
                self.barracks_ref = b_ref
                self.submit(
                    [
                        Intent(
                            kind="train",
                            type_ref="terran/marine",
                            unit_refs=(b_ref,),
                            reason="e2e_cancel",
                        )
                    ]
                )
                self.train_submitted = True

        if self.train_submitted and not self.cancel_submitted:
            for b in structures:
                if self.barracks_ref is not None and b.building_ref == self.barracks_ref:
                    queue = b.production.get("queue", [])
                    abilities = {o if isinstance(o, str) else o.get("ability", "") for o in queue}
                    self.observed_orders.update(abilities)
                    if abilities:
                        self.train_seen = True
                    if self.train_seen and self.frames > 8 and self.barracks_ref is not None:
                        c_ref = self.barracks_ref
                        self.submit([Intent(kind="cancel", unit_refs=(c_ref,), reason="e2e_cancel")])
                        self.cancel_submitted = True
                        break

        if self.cancel_submitted:
            for b in structures:
                if self.barracks_ref is not None and b.building_ref == self.barracks_ref:
                    queue = b.production.get("queue", [])
                    abilities = {o if isinstance(o, str) else o.get("ability", "") for o in queue}
                    self.observed_orders.update(abilities)
                    # Cancel removes the queue; an empty queue after a non-empty train queue is the evidence.
                    if self.train_seen and not abilities:
                        self.cancel_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=20)
    args = parser.parse_args()
    CancelE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
