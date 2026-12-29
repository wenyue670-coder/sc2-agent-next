"""Raw python-sc2 normal-operation non-gas morph probe.

No debug unit creation. Builds a real Baneling Nest, trains a real Zergling
from Larva, then attempts to morph it into a Baneling using raw python-sc2.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not os.environ.get("SC2PATH"):
    from core.user_config import load_config
    from driver import probe_environment

    saved = load_config()
    if saved.sc2_path:
        os.environ["SC2PATH"] = saved.sc2_path
    else:
        os.environ["SC2PATH"] = probe_environment()["sc2_path"]

from sc2.bot_ai import BotAI  # noqa: E402
from sc2.data import Difficulty, Race, Result  # noqa: E402
from sc2.ids.ability_id import AbilityId  # noqa: E402
from sc2.ids.unit_typeid import UnitTypeId  # noqa: E402
from sc2.main import run_game  # noqa: E402
from sc2.maps import get  # noqa: E402
from sc2.player import Bot, Computer  # noqa: E402
from sc2.position import Point2  # noqa: E402


class RawNormalMorphBot(BotAI):
    def __init__(self) -> None:
        self.phase = "start"
        self.build_attempt = 0
        self.candidates: list[Point2] = []

    async def on_step(self, iteration: int) -> None:
        if iteration == 0:
            await self.client.debug_all_resources()
            await self.client.debug_fast_build()
            await self.client.debug_tech_tree()
            self.phase = "build"
            return

        drones = self.workers(UnitTypeId.DRONE)
        if self.phase == "build" and drones:
            if not self.candidates:
                base = self.townhalls.first.position
                self.candidates = [
                    Point2((base.x + 4, base.y)),
                    Point2((base.x - 4, base.y)),
                    Point2((base.x, base.y + 4)),
                    Point2((base.x, base.y - 4)),
                    Point2((base.x + 4, base.y + 4)),
                    Point2((base.x - 4, base.y - 4)),
                ]
            if self.build_attempt < len(self.candidates):
                drone = drones.first
                self.do(drone.build(UnitTypeId.BANELINGNEST, self.candidates[self.build_attempt]))
                self.build_attempt += 1
                self.phase = "wait_nest"
            return

        if self.phase == "wait_nest" and self.structures(UnitTypeId.BANELINGNEST).ready.exists:
            self.phase = "train"
            return

        if self.phase == "train":
            larva = self.units(UnitTypeId.LARVA).first
            if larva is not None:
                self.do(larva.train(UnitTypeId.ZERGLING))
                self.phase = "wait_zergling"
            return

        if self.phase == "wait_zergling" and self.units(UnitTypeId.ZERGLING).exists:
            self.phase = "morph"
            return

        if self.phase == "morph":
            zergling = self.units(UnitTypeId.ZERGLING).first
            if zergling is not None:
                print("RAW NORMAL morph attempt")
                self.do(zergling(AbilityId.MORPHTOBANELING_BANELING))
                self.phase = "done"
            return

        if self.phase == "done" and (
            self.units(UnitTypeId.BANELING).exists or self.units(UnitTypeId.BANELINGCOCOON).exists
        ):
            print("RAW NORMAL MORPH SUCCESS")
            self._morph_ok = True

    async def on_end(self, result: Result) -> None:
        ok = getattr(self, "_morph_ok", False)
        print(f"RAW NORMAL MORPH {'PASS' if ok else 'FAIL'}")


def main() -> None:
    result = run_game(
        get("LadderMap"),
        [Bot(Race.Zerg, RawNormalMorphBot()), Computer(Race.Zerg, Difficulty.Easy)],
        realtime=False,
        game_time_limit=60,
    )
    print("game result", result)


if __name__ == "__main__":
    main()
