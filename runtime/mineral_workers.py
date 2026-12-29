"""Send only eligible idle workers to observed minerals beside a ready own base."""

from collections import Counter

from game.events import Intent
from game.state import BuildingInstance, GameState, UnitInstance

from .macro_utils import _building_center


def idle_mineral_orders(state: GameState, workers: list[UnitInstance], halls: list[BuildingInstance]) -> list[Intent]:
    bases = [_building_center(b) for b in halls if b.progress is None or b.progress >= 1]
    patches = [
        u
        for u in state.units
        if u.owner == -1
        and u.type_ref == "neutral/mineral_field"
        and any(u.pos.distance(center) <= 12 for center in bases)
    ]
    if not patches:
        return []
    assigned = Counter(
        str(o.get("target_tag", o.get("target", "")))
        for u in state.units
        if u.owner == 0
        for o in u.orders
        if "HARVEST_GATHER" in str(o.get("ability", ""))
    )
    intents = []
    for worker in workers:
        if worker.owner != 0 or worker.orders:
            continue
        patch = min(patches, key=lambda p: (assigned[p.unit_ref], worker.pos.distance(p.pos)))
        assigned[patch.unit_ref] += 1
        intents.append(
            Intent(
                kind="use_ability",
                unit_refs=(worker.unit_ref,),
                target=patch.unit_ref,
                params={"ability": "HARVEST_GATHER"},
                reason="macro_minerals",
            )
        )
    return intents
