"""Campaign additions to the ordinary automatic spending ledger. No direct native commands."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from game import GameCatalog, GameState, Point2
from game.events import Intent
from game.state import BuildingInstance, UnitInstance

from .infantry_composition import composition_candidates, mixed_training
from .macro_utils import automatic_worker_available

if TYPE_CHECKING:
    from .macro import MacroConfig

CC = "terran/command_center"
BAY = "terran/engineering_bay"
BAR = "terran/barracks"
LAB = "terran/barracks_tech_lab"
HALLS = {CC, "terran/orbital_command", "terran/planetary_fortress"}


def _ready(b: BuildingInstance) -> bool:
    return b.progress is None or b.progress >= 1


def _building(workers: list[UnitInstance], suffix: str) -> bool:
    return any(str(o.get("ability", "")).upper().endswith("BUILD_" + suffix) for u in workers for o in u.orders)


def _minerals(w: GameState, miners: list[UnitInstance], center: Point2, reason: str) -> list[Intent]:
    patches = [
        u for u in w.units if u.owner == -1 and u.type_ref == "neutral/mineral_field" and u.pos.distance(center) <= 12
    ]
    load = Counter(
        str(o.get("target_tag", o.get("target")))
        for u in w.units
        if u.owner == 0 and u.type_ref == "terran/scv"
        for o in u.orders
    )
    shifts = []
    for miner in miners:
        if not patches:
            break
        patch = min(patches, key=lambda p: (load[p.unit_ref], p.pos.distance(center)))
        load[patch.unit_ref] += 1
        shifts.append(
            Intent(
                kind="use_ability",
                unit_refs=(miner.unit_ref,),
                params={"ability": "HARVEST_GATHER"},
                target=patch.unit_ref,
                reason=reason,
            )
        )
    return shifts


def _shift(w: GameState, workers: list[UnitInstance], site: Point2, home: Point2) -> list[Intent]:
    patches = {u.unit_ref: u.pos for u in w.units if u.owner == -1 and u.type_ref == "neutral/mineral_field"}
    local = [ref for ref, pos in patches.items() if pos.distance(site) <= 12]
    if not local:
        return []
    needed = min(
        3,
        min(12, len(local) * 2)
        - sum(u.owner == 0 and u.type_ref == "terran/scv" and u.pos.distance(site) <= 13 for u in w.units),
    )
    if needed <= 0:
        return []
    miners = [
        u
        for u in workers
        if u.pos.distance(home) <= 12
        and any(
            str(o.get("target_tag", o.get("target"))) in patches
            and patches[str(o.get("target_tag", o.get("target")))].distance(home) <= 12
            for o in u.orders
        )
    ]
    miners.sort(key=lambda u: u.pos.distance(site))
    return _minerals(w, miners[:needed], site, "campaign_shift")


def invest(w: GameState, catalog: GameCatalog, config: MacroConfig, normal: list[Intent]) -> list[Intent]:
    plan: dict[str, Any] = config.campaign or {}
    if not plan or not plan["since"] <= w.game_time < plan["until"]:
        return normal
    own = [b for b in w.buildings if b.owner == 0]
    if plan["danger"]:
        if plan.get("counter") != "HEAVY" or not config.infantry_anti_armor:
            return normal
        ready_bars = [b for b in own if b.type_ref == BAR and _ready(b)]
        labs = {b.building_ref: b for b in own if b.type_ref == LAB}
        return mixed_training(w, ready_bars, labs, normal)
    halls = [b for b in own if b.type_ref in HALLS and b.placement.center is not None]
    if not halls:
        return normal
    site = Point2(*plan["site"]) if plan.get("site") else None
    main = max(halls, key=lambda b: b.placement.center.distance(site) if site and b.placement.center else 0)
    home = main.placement.center
    if home is None or not _ready(main):
        return normal
    me = w.players[0]
    scvs = [u for u in w.units if u.owner == 0 and u.type_ref == "terran/scv"]
    workers = [u for u in scvs if u.unit_ref not in config.unavailable_unit_refs and automatic_worker_available(u)]
    now = w.game_time

    def due(key: str) -> bool:
        return bool(now >= plan["cooldown"].get(key, -1))

    halls_ready = [b for b in halls if _ready(b)]
    infantry = sum(u.owner == 0 and u.type_ref in {"terran/marine", "terran/marauder"} for u in w.units)
    bars = sum(b.type_ref == BAR and _ready(b) for b in own)
    expansion = plan["economy"] == "EXPAND"
    extra = []
    if (
        expansion
        and site
        and workers
        and len(halls) == 1
        and not plan["expanded"]
        and not plan.get("expansion_expired", False)
        and (not config.recovery_mode or (infantry >= 10 and me.minerals >= 700))
        and home.distance(site) > 14
        and (
            due("campaign_expand")
            and not _building(scvs, "COMMANDCENTER")
            and bars >= 2
            and len(scvs) >= 18
            and infantry >= (20 if plan.get("prepare") else 6)
            and me.minerals >= (650 if plan.get("prepare") else 550)
            and me.supply_cap - me.supply_used > 2
        )
    ):
        builder = min(workers, key=lambda u: u.pos.distance(site))
        extra.append(
            Intent(kind="build", type_ref=CC, unit_refs=(builder.unit_ref,), target=site, reason="campaign_expand")
        )
    if expansion and site and len(halls_ready) == 2:
        natural = next((b for b in halls_ready if b.placement.center and b.placement.center.distance(site) <= 6), None)
        if natural:
            pending = sum(
                "SCV" in str(order).upper() for hall in halls_ready for order in hall.production.get("queue", ())
            )
            if len(scvs) + pending >= config.worker_target:
                normal = [i for i in normal if not (i.kind == "train" and i.type_ref == "terran/scv")]
            if due("campaign_shift") and sum(u.pos.distance(home) <= 13 for u in scvs) >= 16:
                extra.extend(_shift(w, workers, site, home))
            if not natural.production.get("queue") and sum(u.pos.distance(site) <= 13 for u in scvs) < 14:
                normal = [
                    replace(i, unit_refs=(natural.building_ref,), reason="campaign_worker")
                    if i.type_ref == "terran/scv" and i.kind == "train"
                    else i
                    for i in normal
                ]

    upgrade = plan["upgrade"]
    bays = [b for b in own if b.type_ref == BAY]
    has_lab = any(b.type_ref == LAB and _ready(b) for b in own)
    want_lab = plan["pierce"] and bars >= 2
    tech = upgrade not in w.upgrades
    # A single producer chain at a time. The pressure route buys a lab first.
    bay_allowed = not (plan["route"] == "PIERCE" and want_lab and not has_lab and now - plan["since"] < 95)
    if (
        tech
        and bay_allowed
        and not bays
        and bars >= 2
        and workers
        and me.minerals >= 300
        and (due("campaign_bay") and not _building(scvs, "ENGINEERINGBAY"))
    ):
        worker = min(workers, key=lambda u: u.pos.distance(home))
        extra.append(
            Intent(kind="build", type_ref=BAY, unit_refs=(worker.unit_ref,), target=home, reason="campaign_bay")
        )
    if (
        tech
        and due("campaign_upgrade")
        and me.vespene >= 100
        and me.minerals >= 175
        and bays
        and (
            plan["route"] != "PIERCE"
            or not want_lab
            or sum(u.owner == 0 and u.type_ref == "terran/marauder" for u in w.units) >= 2
            or now - plan["since"] >= 145
        )
    ) and not any(b.production.get("queue") for b in bays):
        lab = next((b for b in bays if _ready(b)), None)
        if lab:
            extra.append(
                Intent(kind="research", type_ref=upgrade, unit_refs=(lab.building_ref,), reason="campaign_upgrade")
            )

    normal = [replace(i, reason="campaign_barracks") if i.type_ref == BAR and i.kind == "build" else i for i in normal]
    if want_lab or (tech and me.vespene < 100):
        candidates = composition_candidates(
            w,
            catalog,
            normal,
            config.unavailable_unit_refs | frozenset(u.unit_ref for u in scvs if not automatic_worker_available(u)),
            config.recent_addon_hosts,
            marauder_limit=(4 if plan.get("prepare") and plan["counter"] == "UNKNOWN" else 8) if want_lab else 0,
        )
        normal = [
            replace(i, reason="campaign_gas") if i.type_ref == "terran/refinery" else i
            for i in candidates
            if not (i.reason == "adaptive_gas" and me.vespene >= 125)
            if i.type_ref != "terran/refinery" or (due("campaign_gas") and not _building(scvs, "REFINERY"))
        ]
    if me.vespene >= (250 if want_lab else 175) and due("campaign_release") and plan.get("owns_gas"):
        # Release spare gas capacity only if this campaign previously ordered gas.
        refs = {b.building_ref for b in own if b.type_ref == "terran/refinery"}
        miners = [u for u in workers if any(str(o.get("target_tag", o.get("target"))) in refs for o in u.orders)]
        extra.extend(_minerals(w, miners[:3], home, "campaign_release"))
    if len(halls_ready) >= 2:
        # When cash is tight, fill completed barracks before buying further capacity or workers.
        normal.sort(key=lambda i: i.reason == "campaign_barracks" or i.type_ref == "terran/scv")
    return extra + normal
