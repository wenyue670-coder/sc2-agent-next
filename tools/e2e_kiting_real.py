"""Real-machine kiting / stutter-step multi-frame E2E smoke test.

Spawns a Marine and an enemy Zergling, then alternates attack/move intents for
many frames and verifies that both MOVE and ATTACK orders appear repeatedly.
This checks the stability of the kiting loop, not just a single command.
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


class KitingE2E(E2EHarness):
    def __init__(self, game_seconds: int = 30) -> None:
        super().__init__(
            name="kiting",
            game_seconds=game_seconds,
            debug_spawn_units=[("terran/marine", 1, 1), ("zerg/zergling", 1, 2)],
        )
        self.started = False
        self.marine_ref: str | None = None
        self.enemy_ref: str | None = None
        self.phase = "attack"
        self.last_toggle_frame = 0
        self.move_count = 0
        self.attack_count = 0
        self.add_assertion("frames_received", lambda _: self.frames > 0)
        self.add_assertion("started", lambda _: self.started)
        self.add_assertion("move_count", lambda _: self.move_count >= 2)
        self.add_assertion("attack_count", lambda _: self.attack_count >= 2)

    def _marine_pos(self, raw: Any, ref: str) -> tuple[float, float]:
        for u in raw.units:
            if u.unit_ref == ref:
                return u.pos.x, u.pos.y
        return 0.0, 0.0

    def on_frame(self, raw: Any) -> None:
        marines = [u for u in raw.units if u.owner == 0 and u.type_ref == "terran/marine"]
        enemies = [u for u in raw.units if u.owner not in (0, -1)]

        if not self.started and self.frames >= 5 and marines and enemies:
            mref = marines[0].unit_ref
            eref = enemies[0].unit_ref
            self.marine_ref = mref
            self.enemy_ref = eref
            self.submit(
                [
                    Intent(
                        kind="attack",
                        unit_refs=(mref,),
                        target=Point2(enemies[0].pos.x, enemies[0].pos.y),
                        reason="e2e_kiting",
                    )
                ]
            )
            self.phase = "move"
            self.last_toggle_frame = self.frames
            self.started = True

        if self.started and self.marine_ref is not None:
            mref = self.marine_ref
            if self.frames - self.last_toggle_frame >= 8:
                if self.phase == "attack":
                    enemy_pos = None
                    if self.enemy_ref is not None:
                        eref = self.enemy_ref
                        enemy_pos = next((u.pos for u in raw.units if u.unit_ref == eref), None)
                    if enemy_pos is not None:
                        self.submit(
                            [
                                Intent(
                                    kind="attack",
                                    unit_refs=(mref,),
                                    target=Point2(enemy_pos.x, enemy_pos.y),
                                    reason="e2e_kiting",
                                )
                            ]
                        )
                    self.phase = "move"
                else:
                    mx, my = self._marine_pos(raw, mref)
                    self.submit(
                        [
                            Intent(
                                kind="move",
                                unit_refs=(mref,),
                                target=Point2(mx + 3.0, my + 3.0),
                                reason="e2e_kiting",
                            )
                        ]
                    )
                    self.phase = "attack"
                self.last_toggle_frame = self.frames

            for u in raw.units:
                if u.unit_ref == mref:
                    abilities = {o.get("ability", "") for o in u.orders}
                    if "MOVE" in abilities:
                        self.move_count += 1
                    if "ATTACK" in abilities:
                        self.attack_count += 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=30)
    args = parser.parse_args()
    KitingE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
