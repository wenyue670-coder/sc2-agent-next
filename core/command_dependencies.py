"""Bounded waits for implicit command dependencies, not extra player requests."""

from collections.abc import Callable
from typing import Any

from core.service_context import CommandContext
from core.training_supply import implicit_training_supply
from game import GameCatalog, GameState, Point2
from game.events import Intent
from runtime.macro import race_supply_types
from runtime.orders import structure_center

OBSERVATION_GRACE_SECONDS = 3.0


def _queued_type(item: Any, ref: str, ability: str) -> bool:
    values = item.values() if isinstance(item, dict) else (item,)
    return any(str(value).upper() in {ref.upper(), ability.upper()} for value in values if value)


class CommandDependencies:
    """Respect observed work; briefly wait for a successful submission to appear.

    Unobserved submissions expire so native rejection cannot strand a request.
    Observation always wins; no claim of success is made before the game reports it.
    """

    def __init__(self) -> None:
        self._recent: dict[str, tuple[float, int]] = {}

    def record(self, intents: list[Intent], state: GameState) -> None:
        counts: dict[str, int] = {}
        for intent in intents:
            if intent.kind in {"build", "train", "morph"} and intent.type_ref:
                counts[intent.type_ref] = counts.get(intent.type_ref, 0) + 1
        for ref, count in counts.items():
            previous = self._recent.get(ref)
            total = count + (previous[1] if previous and previous[0] == state.game_time else 0)
            self._recent[ref] = (state.game_time, total)

    def pending(self, state: GameState, catalog: GameCatalog, ref: str) -> int:
        ability = str(catalog.resolve(ref).production_ability or "")
        observed = sum(
            b.owner == 0 and b.type_ref == ref and b.progress is not None and b.progress < 1 for b in state.buildings
        )
        observed += sum(
            _queued_type(item, ref, ability)
            for b in state.buildings
            if b.owner == 0
            for item in b.production.get("queue", ())
        )
        if any(_queued_type(order, ref, ability) for u in state.units if u.owner == 0 for order in u.orders):
            observed = max(1, observed)
        self._recent = {
            key: value
            for key, value in self._recent.items()
            if 0 <= state.game_time - value[0] < OBSERVATION_GRACE_SECONDS
        }
        return max(observed, self._recent.get(ref, (0, 0))[1])

    def supply(self, p: CommandContext) -> list[Intent]:
        assert p._last_enriched is not None
        state = p._last_enriched
        refs = race_supply_types(p.config.race)
        if any(self.pending(state, p.catalog, ref) for ref in refs if ref):
            return []
        return implicit_training_supply(
            state,
            p.catalog,
            race=p.config.race,
            worker_target=p.config.worker_target,
            army_target=p.config.min_marines,
            unavailable_unit_refs=frozenset(p.pool.user_leased) if p.pool is not None else frozenset(),
        )

    def start_prerequisite(
        self, p: CommandContext, ref: str, build: Callable[..., dict[str, Any]], submit: Callable[[list[Intent]], None]
    ) -> dict[str, Any]:
        state = p._last_enriched
        if state is None:
            return {"ok": False, "error": "对局没在运行"}
        try:
            entry = p.catalog.resolve(ref)
        except KeyError:
            return {"ok": False, "error": f"目录里没有 {ref}"}
        if self.pending(state, p.catalog, ref):
            return {"ok": True, "queued": True, "message": f"等待已有 {ref} 完成"}
        player = state.players.get(0)
        if (
            player is None
            or player.minerals < int(entry.costs.get("minerals", 0))
            or player.vespene < int(entry.costs.get("vespene", 0))
        ):
            return {"ok": False, "error": "前置建筑资源不足，等待资源就绪"}
        buildings = [b for b in state.buildings if b.owner == 0]
        if entry.is_addon:
            parents = [
                b
                for b in buildings
                if b.type_ref in entry.produced_by
                and (b.progress is None or b.progress >= 1)
                and not b.production.get("queue")
            ]
            if not parents:
                return {"ok": False, "error": "还没有空闲且完工的生产建筑"}
            intent = Intent(
                kind="build",
                type_ref=ref,
                target=Point2(*(structure_center(parents[0]) or (0.0, 0.0))),
                unit_refs=(parents[0].building_ref,),
                reason="user_macro",
            )
            kind = "addon"
        elif entry.morphs_from:
            sources = [
                b
                for b in buildings
                if b.type_ref == entry.morphs_from
                and (b.progress is None or b.progress >= 1)
                and not b.production.get("queue")
            ]
            if not sources:
                return {"ok": False, "error": f"没有空闲且完工的 {entry.morphs_from}"}
            intent = Intent(kind="morph", type_ref=ref, unit_refs=(sources[0].building_ref,), reason="user_macro")
            kind = "morph"
        else:
            return build(ref, 1)
        submit([intent])
        return {"ok": True, "started": ref, "kind": kind, "message": f"已开始 {ref}"}
