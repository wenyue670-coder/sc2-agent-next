"""Real-machine transport load/unload E2E using the shared harness."""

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


class TransportE2E(E2EHarness):
    def __init__(self, game_seconds: int = 20) -> None:
        super().__init__(
            name="transport",
            game_seconds=game_seconds,
            debug_spawn_units=[("terran/medivac", 1, 1), ("terran/marine", 1, 1)],
        )
        self.load_submitted = False
        self.unload_submitted = False
        self.load_seen = False
        self.unload_seen = False
        self.medivac_ref: str | None = None
        self.marine_ref: str | None = None
        self.observed_load: set[str] = set()
        self.observed_unload: set[str] = set()
        self.add_assertion("load_submitted", lambda _: self.load_submitted)
        self.add_assertion("load_seen", lambda _: self.load_seen)
        self.add_assertion("unload_submitted", lambda _: self.unload_submitted)
        self.add_assertion("unload_seen", lambda _: self.unload_seen)

    def on_frame(self, raw) -> None:
        units = [u for u in raw.units if u.owner == 0]
        if not self.load_submitted and self.frames >= 5:
            medivacs = [u for u in units if u.type_ref == "terran/medivac"]
            marines = [u for u in units if u.type_ref == "terran/marine"]
            if medivacs and marines:
                mref = medivacs[0].unit_ref
                rref = marines[0].unit_ref
                self.medivac_ref = mref
                self.marine_ref = rref
                self.submit([Intent(kind="load", unit_refs=(mref,), target=rref, reason="e2e_transport")])
                self.load_submitted = True

        if self.load_submitted and not self.unload_submitted:
            for u in units:
                if self.medivac_ref is not None and u.unit_ref == self.medivac_ref:
                    abilities = {o.get("ability", "") for o in u.orders}
                    self.observed_load.update(abilities)
                    if "LOAD_MEDIVAC" in abilities or "LOAD" in abilities:
                        self.load_seen = True
                    if (
                        self.load_seen
                        and self.marine_ref is not None
                        and all(x.unit_ref != self.marine_ref for x in units)
                    ):
                        unload_point = Point2(u.pos.x + 3.0, u.pos.y + 3.0)
                        self.submit(
                            [
                                Intent(
                                    kind="unload",
                                    unit_refs=(self.medivac_ref,),
                                    target=unload_point,
                                    reason="e2e_transport",
                                )
                            ]
                        )
                        self.unload_submitted = True
                    break

        if self.unload_submitted:
            for u in units:
                abilities = {o.get("ability", "") for o in u.orders}
                self.observed_unload.update(abilities)
                if "UNLOADALLAT_MEDIVAC" in abilities or "UNLOADALLAT" in abilities or "UNLOADALL" in abilities:
                    self.unload_seen = True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=20)
    args = parser.parse_args()
    TransportE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
