"""Real-machine micro-operation E2E using the shared harness."""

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


class MicroE2E(E2EHarness):
    def __init__(self, game_seconds: int = 20) -> None:
        super().__init__(
            name="micro",
            game_seconds=game_seconds,
            debug_spawn_units=[("terran/marine", 1, 2)],
        )
        self.submitted = False
        self.follow_refs: set[str] = set()
        self.ability_refs: set[str] = set()
        self.patrol_refs: set[str] = set()
        self.stop_unit_ref: str | None = None
        self.focus_refs: set[str] = set()
        self.enemy_ref: str | None = None
        self.seen_follow = False
        self.seen_ability = False
        self.seen_patrol = False
        self.seen_stop = False
        self.seen_focus = False
        self.stop_primed = False
        self.stop_sent = False
        self.add_assertion("submitted", lambda _: self.submitted)
        self.add_assertion("follow", lambda _: self.seen_follow)
        self.add_assertion("use_ability", lambda _: self.seen_ability)
        self.add_assertion("patrol", lambda _: self.seen_patrol)
        self.add_assertion("stop", lambda _: self.seen_stop)
        self.add_assertion("focus_fire", lambda _: self.seen_focus)

    def on_frame(self, raw) -> None:
        units = [u for u in raw.units if u.owner == 0 and u.type_ref == "terran/scv"]
        enemies = [u for u in raw.units if u.owner not in (0, -1)]

        if not self.submitted and self.frames >= 5 and units and len(units) >= 5 and enemies:
            self.enemy_ref = enemies[0].unit_ref
            self.follow_refs.add(units[0].unit_ref)
            self.ability_refs.add(units[1].unit_ref)
            self.patrol_refs.add(units[2].unit_ref)
            self.stop_unit_ref = units[3].unit_ref
            self.focus_refs.add(units[4].unit_ref)
            self.submit(
                [
                    Intent(
                        kind="follow",
                        unit_refs=(units[0].unit_ref,),
                        target=units[1].unit_ref,
                        reason="e2e_micro",
                    ),
                    Intent(
                        kind="use_ability",
                        unit_refs=(units[1].unit_ref,),
                        params={"ability": "HOLDPOSITION"},
                        reason="e2e_micro",
                    ),
                    Intent(
                        kind="patrol",
                        unit_refs=(units[2].unit_ref,),
                        target=Point2(units[2].pos.x + 5.0, units[2].pos.y + 5.0),
                        reason="e2e_micro",
                    ),
                    Intent(
                        kind="focus_fire",
                        unit_refs=(units[4].unit_ref,),
                        target=self.enemy_ref,
                        reason="e2e_micro",
                    ),
                ]
            )
            self.submitted = True

        if self.submitted:
            for u in raw.units:
                abilities = {o.get("ability", "") for o in u.orders}
                if u.unit_ref in self.follow_refs and "MOVE" in abilities:
                    self.seen_follow = True
                if u.unit_ref in self.ability_refs and "HOLDPOSITION" in abilities:
                    self.seen_ability = True
                if u.unit_ref in self.patrol_refs and "PATROL" in abilities:
                    self.seen_patrol = True
                if u.unit_ref in self.focus_refs and "ATTACK" in abilities:
                    self.seen_focus = True

        # Stop is one-shot and transient; first give the unit a move, then stop it.
        if self.stop_unit_ref is not None and not self.stop_primed and self.frames > 8:
            sref = self.stop_unit_ref
            self.submit(
                [
                    Intent(
                        kind="move",
                        unit_refs=(sref,),
                        target=Point2(10.0, 10.0),
                        reason="e2e_micro_stop_prime",
                    )
                ]
            )
            self.stop_primed = True

        if self.stop_primed and not self.stop_sent and self.stop_unit_ref is not None:
            sref = self.stop_unit_ref
            for u in raw.units:
                if u.unit_ref == sref:
                    abilities = {o.get("ability", "") for o in u.orders}
                    if "MOVE" in abilities:
                        self.submit([Intent(kind="stop", unit_refs=(sref,), reason="e2e_micro")])
                        self.stop_sent = True
                    break

        if self.stop_sent and self.stop_unit_ref is not None:
            sref = self.stop_unit_ref
            for u in raw.units:
                if u.unit_ref == sref:
                    abilities = {o.get("ability", "") for o in u.orders}
                    if "MOVE" not in abilities or "STOP" in abilities:
                        self.seen_stop = True
                    break


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=20)
    args = parser.parse_args()
    MicroE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
