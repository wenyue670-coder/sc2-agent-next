"""Real-machine multi-unit coordinated micro E2E smoke test.

Spawns 3 Marines + 1 Medivac + 1 enemy Zergling, then verifies:
1. all Marines receive a MOVE order together;
2. all Marines receive an ATTACK order together;
3. the Medivac receives a LOAD order for one Marine.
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


class SquadE2E(E2EHarness):
    def __init__(self, game_seconds: int = 30) -> None:
        super().__init__(
            name="squad",
            game_seconds=game_seconds,
            debug_spawn_units=[
                ("terran/marine", 3, 1),
                ("terran/medivac", 1, 1),
                ("zerg/zergling", 1, 2),
            ],
        )
        self.phase = 0  # 0 init, 1 move, 2 attack, 3 load, 4 done
        self.marine_refs: list[str] = []
        self.medivac_ref: str | None = None
        self.enemy_ref: str | None = None
        self.move_seen = 0
        self.attack_seen = 0
        self.load_seen = False
        self.add_assertion("frames_received", lambda _: self.frames > 0)
        self.add_assertion("squad_started", lambda _: self.phase >= 1)
        self.add_assertion("move_seen", lambda _: self.move_seen >= 3)
        self.add_assertion("attack_seen", lambda _: self.attack_seen >= 3)
        self.add_assertion("load_seen", lambda _: self.load_seen)

    def on_frame(self, raw: Any) -> None:
        marines = [u for u in raw.units if u.owner == 0 and u.type_ref == "terran/marine"]
        medivacs = [u for u in raw.units if u.owner == 0 and u.type_ref == "terran/medivac"]
        enemies = [u for u in raw.units if u.owner not in (0, -1)]

        if self.phase == 0 and self.frames >= 5 and len(marines) >= 3 and medivacs and enemies:
            self.marine_refs = [u.unit_ref for u in marines[:3]]
            self.medivac_ref = medivacs[0].unit_ref
            self.enemy_ref = enemies[0].unit_ref
            self.submit(
                [
                    Intent(
                        kind="move",
                        unit_refs=tuple(self.marine_refs),
                        target=Point2(marines[0].pos.x + 5.0, marines[0].pos.y + 5.0),
                        reason="e2e_squad_move",
                    )
                ]
            )
            self.phase = 1

        if self.phase == 1:
            self.move_seen = sum(
                1
                for u in raw.units
                if u.unit_ref in self.marine_refs and any(o.get("ability", "") == "MOVE" for o in u.orders)
            )
            if self.move_seen >= 3 and self.frames > 10 and self.enemy_ref is not None:
                eref = self.enemy_ref
                enemy_pos = next((u.pos for u in raw.units if u.unit_ref == eref), None)
                if enemy_pos is not None:
                    self.submit(
                        [
                            Intent(
                                kind="attack",
                                unit_refs=tuple(self.marine_refs),
                                target=Point2(enemy_pos.x, enemy_pos.y),
                                reason="e2e_squad_attack",
                            )
                        ]
                    )
                    self.phase = 2

        if self.phase == 2:
            self.attack_seen = sum(
                1
                for u in raw.units
                if u.unit_ref in self.marine_refs and any(o.get("ability", "") == "ATTACK" for o in u.orders)
            )
            if self.attack_seen >= 3 and self.frames > 15 and self.medivac_ref is not None and self.marine_refs:
                med_ref = self.medivac_ref
                self.submit(
                    [
                        Intent(
                            kind="load",
                            unit_refs=(med_ref,),
                            target=self.marine_refs[0],
                            reason="e2e_squad_load",
                        )
                    ]
                )
                self.phase = 3

        if self.phase == 3:
            for u in raw.units:
                if (
                    self.medivac_ref is not None
                    and u.unit_ref == self.medivac_ref
                    and any(o.get("ability", "") == "LOAD" for o in u.orders)
                ):
                    self.load_seen = True
            if self.load_seen:
                self.phase = 4


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("game_seconds", nargs="?", type=int, default=30)
    args = parser.parse_args()
    SquadE2E(game_seconds=args.game_seconds).run()


if __name__ == "__main__":
    main()
