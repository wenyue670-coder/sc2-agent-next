"""Protect automatic barracks orders against repeated native reachability failures."""

from dataclasses import dataclass, field
from typing import Any

from game.events import Intent

from .production_space import bases, free_pad, overflow, worth_building


@dataclass(slots=True)
class BarracksPlacementGuard:
    # One instance per match. Only remember an actual build, never its requested anchor.
    issued: dict[int, tuple[float, float, float]] = field(default_factory=dict)
    blocked: dict[tuple[float, float], float] = field(default_factory=dict)
    retry: dict[int, float] = field(default_factory=dict)
    exhausted: dict[tuple[Any, ...], tuple[float, int]] = field(default_factory=dict)

    def native_error(self, error: Any, now: float) -> dict[str, Any]:
        ability = getattr(error, "ability_id", None)
        result = getattr(error, "result", None)
        if getattr(ability, "value", ability) != 321 or getattr(result, "value", result) != 208:
            return {}
        tag = int(getattr(error, "unit_tag", 0) or 0)
        sent = self.issued.pop(tag, None)
        if not sent or not 0 <= now - sent[0] <= 8:
            return {}
        at, x, y = sent
        self.blocked[x, y] = now + 30
        self.retry[tag] = now + 6
        return {"barracks_placement_context": {"at": at, "placement": [x, y]}}

    async def build(self, bot: Any, worker: Any, kind: Any, near: Any, intent: Intent) -> None:
        now = float(bot.time)
        tag = int(worker.tag)
        self.issued = {t: r for t, r in self.issued.items() if 0 <= now - r[0] <= 8}
        self.retry = {t: until for t, until in self.retry.items() if now < until}
        self.blocked = {xy: until for xy, until in self.blocked.items() if now < until}
        if tag in self.retry:
            return
        anchors = bases(bot, near)
        pending = [(x, y) for at, x, y in self.issued.values() if now - at < 5]
        # Changing builder does not create new space. A newly completed hall should retry immediately.
        key = (intent.type_ref, tuple((q.x, q.y) for q in anchors))
        until, attempt = self.exhausted.get(key, (0, 0))
        if anchors and now < until:
            return
        # Keep the original footprint and add-on check. If the first site is
        # inaccessible try two nearby anchors, still inside the original area.
        for offset, radius in [((0, 0), 10), ((4, 0), 4), ((-4, 0), 4)]:
            spot = await bot.find_placement(kind, near=near.offset(offset), max_distance=radius, addon_place=True)
            if spot is None or (spot.x, spot.y) in self.blocked or not free_pad(bot, spot, pending):
                continue
            distance = await bot.client.query_pathing(worker, spot)
            if not worth_building(distance, worker, spot):
                continue
            break
        else:
            spot = await overflow(bot, worker, kind, anchors, self.blocked, pending, attempt) if anchors else None
        if spot is not None:
            worker.build(kind, spot)
            self.issued[tag] = (now, float(spot.x), float(spot.y))
            self.exhausted.pop(key, None)
            return
        if anchors:
            self.exhausted = {k: v for k, v in self.exhausted.items() if v[0] >= now - 35}
            self.exhausted[key] = (now + min(12, 4 + 2 * attempt), attempt + 1)
        self.retry[tag] = now + 6
        bot._report_apply_error(intent, "no reachable barracks site with add-on space")
