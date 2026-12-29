"""Count observed pending infantry orders before filling idle producer slots."""

from collections.abc import Sequence

from game.state import BuildingInstance, GameState

MAX_SUSTAIN_MARINES = 84


def infantry_slots(buildings: Sequence[BuildingInstance], current: int, target: int) -> list[BuildingInstance]:
    pending = 0
    for building in buildings:
        for item in building.production.get("queue", ()):
            refs = (
                [item]
                if isinstance(item, str)
                else [item.get(k) for k in ("type_ref", "unit", "ability")]
                if isinstance(item, dict)
                else []
            )
            if any(
                isinstance(ref, str) and ref.upper() in {"TERRAN/MARINE", "BARRACKSTRAIN_MARINE", "TRAIN_MARINE"}
                for ref in refs
            ):
                pending += 1
    idle = [b for b in buildings if not b.production.get("queue") and (b.progress is None or b.progress >= 1)]
    return idle[: max(0, target - current - pending)]


def depot_covered(state: GameState, supply_type: str, buffer: int) -> bool:
    """Allow a second depot for large production waves only when one will fall short."""
    pending = sum(
        b.owner == 0 and b.type_ref == supply_type and b.progress is not None and 0 <= b.progress < 1
        for b in state.buildings
    )
    if not pending:
        return False
    if buffer < 16 or supply_type != "terran/supply_depot" or 0 not in state.players:
        return True
    me = state.players[0]
    return pending >= 2 or me.supply_cap + 8 >= 200 or me.supply_cap + 8 - me.supply_used > buffer
