"""Observed armored-ground pressure enables a small marine/marauder mix.

Only the adaptive Terran policy calls this. Prerequisites, refinery orders and
single-ref costs still pass through the existing automatic batch filter/ledger.
"""

from game.catalog import GameCatalog
from game.events import Intent
from game.state import BuildingInstance, GameState, UnitInstance

from .macro_utils import _building_center


def composition_candidates(
    state: GameState,
    catalog: GameCatalog,
    candidates: list[Intent],
    unavailable: frozenset[str],
    recent_addon_hosts: frozenset[str] = frozenset(),
    *,
    marauder_limit: int = 8,
) -> list[Intent]:
    own = [b for b in state.buildings if b.owner == 0]
    bars = [b for b in own if b.type_ref == "terran/barracks" and (b.progress is None or b.progress >= 1)]
    halls = [b for b in own if b.type_ref in {"terran/command_center", "terran/orbital_command"}]
    all_workers = [u for u in state.units if u.owner == 0 and u.type_ref == "terran/scv"]
    workers = [u for u in all_workers if u.unit_ref not in unavailable]
    player = state.players.get(0)
    if player is None or not halls:
        return candidates
    extras: list[Intent] = []
    refineries = [b for b in own if b.type_ref == "terran/refinery"]
    if not refineries:
        geysers = [
            u
            for u in state.units
            if u.owner == -1
            and u.type_ref == "neutral/vespene_geyser"
            and u.pos.distance(_building_center(halls[0])) < 15
        ]
        builders = [u for u in workers if not u.orders or all("HARVEST" in str(o.get("ability", "")) for o in u.orders)]
        if geysers and builders:
            geyser = min(geysers, key=lambda u: u.pos.distance(_building_center(halls[0])))
            builder = min(builders, key=lambda u: u.pos.distance(geyser.pos))
            extras.append(
                Intent(
                    kind="build",
                    type_ref="terran/refinery",
                    unit_refs=(builder.unit_ref,),
                    target=geyser.unit_ref,
                    reason="adaptive_armor",
                )
            )
    for refinery in refineries:
        if refinery.progress is not None and refinery.progress < 1:
            continue

        def on_gas(unit: UnitInstance, refinery_ref: str = refinery.building_ref) -> bool:
            return any(
                "HARVEST" in str(o.get("ability", "")) and str(o.get("target_tag", o.get("target"))) == refinery_ref
                for o in unit.orders
            )

        assigned = max(sum(on_gas(u) for u in all_workers), refinery.assigned_harvesters)
        miners = [
            u
            for u in workers
            if not on_gas(u) and (not u.orders or all("HARVEST" in str(o.get("ability", "")) for o in u.orders))
        ]
        miners.sort(key=lambda u: u.pos.distance(_building_center(refinery)))
        for miner in miners[: max(0, 3 - assigned)]:
            extras.append(
                Intent(
                    kind="use_ability",
                    unit_refs=(miner.unit_ref,),
                    target=refinery.building_ref,
                    params={"ability": "HARVEST_GATHER"},
                    reason="adaptive_gas",
                )
            )
    if not marauder_limit:
        return extras + candidates
    labs = {b.building_ref: b for b in own if b.type_ref == "terran/barracks_tech_lab"}
    free_bars = [
        b
        for b in bars
        if b.building_ref not in recent_addon_hosts
        and not b.production.get("queue")
        and not b.production.get("addon_ref")
    ]
    # Rotate a quiet producer if native placement refuses its addon; training on all
    # other producers continues. No speculative completion or unpaid cost is assumed.
    if len(labs) < min(2, max(1, len(bars) // 2)) and free_bars:
        bar = free_bars[int(state.game_time // 5) % len(free_bars)]
        extras.append(
            Intent(
                kind="build",
                type_ref="terran/barracks_tech_lab",
                unit_refs=(bar.building_ref,),
                target=_building_center(bar),
                reason="adaptive_armor",
            )
        )
    return extras + mixed_training(state, bars, labs, candidates, marauder_limit)


def mixed_training(
    state: GameState,
    bars: list[BuildingInstance],
    labs: dict[str, BuildingInstance],
    candidates: list[Intent],
    marauder_limit: int = 8,
) -> list[Intent]:
    """Use completed tech labs even when investment and construction are suspended."""
    player = state.players[0]
    extras = []
    marauders = sum(u.owner == 0 and u.type_ref == "terran/marauder" for u in state.units)
    pending = sum("MARAUDER" in str(q).upper() for b in bars for q in b.production.get("queue", ()))
    replacements: set[str] = set()
    if player.vespene >= 25 and player.minerals >= 100:
        for bar in bars:
            lab = labs.get(str(bar.production.get("addon_ref")))
            if lab is None or (lab.progress is not None and lab.progress < 1) or bar.production.get("queue"):
                continue
            if marauders + pending + len(replacements) >= marauder_limit:
                break
            replacements.add(bar.building_ref)
            extras.append(
                Intent(kind="train", type_ref="terran/marauder", unit_refs=(bar.building_ref,), reason="adaptive_armor")
            )
    return extras + [
        i
        for i in candidates
        if not (i.kind == "train" and i.type_ref == "terran/marine" and i.unit_refs[0] in replacements)
    ]
