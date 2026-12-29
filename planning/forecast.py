"""Short-horizon estimates from the player's observations. Timers use game seconds."""

from __future__ import annotations

from collections import deque
from math import ceil
from typing import Any

from game.approach import Tracks, approaching
from game.state import GameState
from planning.battlefield import BASE_RADIUS, SUPPORT, WORKERS, base_centres

DEPOT = "terran/supply_depot"
HORIZON = 30


class Forecast:
    def __init__(self) -> None:
        self.samples: deque[tuple[float, int]] = deque(maxlen=32)
        self.tracks: Tracks = {}
        self.last = -1.0
        self.push: tuple[float, int, int] | None = None

    def check_push(self, now: float, minerals: int, facts: dict[str, Any], outlook: dict[str, Any]) -> None:
        """An unchanged army with increasing float warrants a check, not a new target."""
        active = any(
            t.get("name") == "sustain_push" and t.get("stage") == "attack" and t.get("status") == "RUNNING"
            for t in facts.get("tactics", [])
        )
        army = facts.get("army", 0)
        if not active or army < 20:
            self.push = None
            return
        if self.push is None or self.push[1] != army or not 0 <= now - self.push[0] <= 180:
            self.push = (now, army, minerals)
            return
        t, _, previous = self.push
        if now - t >= 60 and minerals >= 1000 and minerals - previous >= 300:
            outlook["check_progress"] = True
            note = f"进攻阶段与 {int(now - t)} 秒前同为 {army} 个战斗单位，矿增加 {minerals - previous}。请核对目标、未侦察区域和部队路径"
            outlook["summary"] = "。".join(filter(None, [outlook.get("summary"), note]))

    def observe(self, state: GameState) -> dict[str, Any]:
        now = state.game_time
        me = state.players.get(0)
        if now < self.last or now - self.last > 5 or not me:
            self.push = None
            self.samples.clear()
            self.tracks.clear()
        self.last = now
        if not me or me.supply_cap <= 0:
            return {}
        arrivals_at_base = approaching(
            self.tracks,
            now,
            (u for u in state.units if u.type_ref not in WORKERS | SUPPORT),
            base_centres(state),
            BASE_RADIUS,
        )
        inbound = len(arrivals_at_base)
        approach_eta = ceil(min(arrivals_at_base.values())) if inbound else None
        used = int(me.supply_used)
        free = max(0, int(me.supply_cap) - used)
        if not self.samples or now - self.samples[-1][0] >= 1:
            self.samples.append((now, used))
        while self.samples and now - self.samples[0][0] > HORIZON:
            self.samples.popleft()
        start, initial = self.samples[0]
        elapsed = now - start
        # Net growth is conservative when losses coincide with production.
        rate = max(0.0, (used - initial) / elapsed) if elapsed >= 10 else 0.0
        depots = [b for b in state.buildings if b.owner == 0 and b.type_ref == DEPOT]
        arrivals = sorted(ceil(21 * (1 - b.progress)) for b in depots if b.progress is not None and 0 <= b.progress < 1)
        added = 0
        eta = None
        if rate and me.supply_cap < 200:
            for due in [*arrivals, HORIZON + 1]:
                hit = ceil((free + added) / rate)
                if hit < due and hit <= HORIZON:
                    eta = hit
                    break
                added += 8
        reserve = bool(13 <= used < 15 and me.supply_cap == 15 and not depots and me.minerals < 100 and now < 40)
        notes = []
        if inbound:
            notes.append(
                f"{inbound} 个可见敌方单位正接近基地，按当前速度最快约 {approach_eta} 秒进入 {BASE_RADIUS} 格范围"
            )
        if arrivals:
            notes.append(f"在建补给站 {len(arrivals)} 座，最快约 {arrivals[0]} 秒后完工")
        if eta is not None:
            notes.append(f"按近 {int(elapsed)} 秒人口净增速，约 {eta} 秒后触顶" if eta else "人口已满")
        elif rate:
            notes.append(f"按当前趋势，未来 {HORIZON} 秒预计净增 {ceil(rate * HORIZON)} 人口")
        return {
            "inbound": inbound,
            "approach_eta": approach_eta,
            "supply_eta": eta,
            "horizon": HORIZON,
            "demand": ceil(rate * HORIZON),
            "depot_eta": arrivals[0] if arrivals else None,
            "reserve_opening": reserve,
            "summary": "。".join(notes),
        }
