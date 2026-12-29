"""One spending queue for infantry, support, research and the existing economic plan."""

from dataclasses import replace
from typing import Any

from game import BuildingInstance, GameState, UnitInstance
from game.catalog import GameCatalog
from game.events import Intent

from .campaign_orders import HALLS, _building, _minerals, _ready, invest
from .infantry_composition import composition_candidates, mixed_training
from .macro_utils import _building_center, automatic_worker_available

T = "terran/"


def compose(w: GameState, catalog: GameCatalog, config: Any, normal: list[Intent]) -> list[Intent]:
    a = config.arsenal
    goal = a["targets"]
    me = w.players[0]
    now = w.game_time
    plan = config.campaign or {}
    own = [b for b in w.buildings if b.owner == 0]
    halls = [b for b in own if b.type_ref in HALLS and _ready(b)]
    scvs = [u for u in w.units if u.owner == 0 and u.type_ref == T + "scv"]
    free = config.unavailable_unit_refs
    if not halls or len(scvs) < 13:
        return normal
    home = _building_center(halls[0])

    def structures(kind: str) -> list[BuildingInstance]:
        return [b for b in own if b.type_ref == T + kind]

    def ready(kind: str) -> list[BuildingInstance]:
        return [b for b in structures(kind) if _ready(b)]

    def idle(b: BuildingInstance) -> bool:
        return not b.production.get("queue") and b.building_ref not in free

    def due(reason: str) -> bool:
        return bool(now >= a["cooldown"].get("arms_" + reason, 0))

    def add(kind: str, key: str, b: BuildingInstance) -> None:
        if idle(b) and due(key):
            extra.append(
                Intent(
                    kind=kind,
                    type_ref=T + key,
                    unit_refs=(b.building_ref,),
                    target=_building_center(b) if kind == "build" else None,
                    reason="arms_" + key,
                )
            )

    bars = ready("barracks")
    if not bars:
        return normal
    inf = sum(u.owner == 0 and u.type_ref in {T + "marine", T + "marauder"} for u in w.units)
    danger = a.get("danger") or plan.get("danger") or (config.recovery_mode and inf < 12)
    building = [u for u in scvs if u.unit_ref not in free and automatic_worker_available(u)]
    gas = structures("refinery")
    refs = {b.building_ref for b in gas}

    def target(u: UnitInstance) -> str:
        return str(next((o.get("target_tag") or o.get("target") for o in u.orders), ""))

    miners = [u for u in building if target(u) not in refs]
    extra: list[Intent] = []
    income: list[Intent] = []
    # Do not pull miners from another refinery. Each worker has one destination.
    if due("gas") and not danger:
        for ref in ready("refinery"):
            n = max(ref.assigned_harvesters, sum(target(u) == ref.building_ref for u in scvs))
            if n > 1 and me.vespene > 650 and me.minerals < 250 and due("release"):
                pool = [u for u in building if target(u) == ref.building_ref]
                income.extend(_minerals(w, pool[:1], _building_center(ref), "arms_release"))
            if n >= 3 or me.vespene >= 450:
                continue
            for worker in sorted(miners, key=lambda u: u.pos.distance(_building_center(ref)))[: 3 - n]:
                income.append(
                    Intent(
                        kind="use_ability",
                        unit_refs=(worker.unit_ref,),
                        target=ref.building_ref,
                        params={"ability": "HARVEST_GATHER"},
                        reason="arms_gas",
                    )
                )
                miners.remove(worker)
    can_build = not danger and bool(miners)
    desired_gas = (
        1 + int(len(scvs) >= 19 and len(bars) >= 2) + int(len(halls) > 1 and len(scvs) >= 28) + int(len(scvs) >= 36)
    )
    if (
        can_build
        and len(gas) < desired_gas
        and due("refinery")
        and not _building(scvs, "REFINERY")
        and me.vespene < 350
    ):
        geysers = [
            u
            for u in w.units
            if u.owner == -1
            and u.type_ref == "neutral/vespene_geyser"
            and any(u.pos.distance(_building_center(h)) < 13 for h in halls)
            and all(u.pos.distance(_building_center(g)) > 3 for g in gas)
        ]
        if geysers:
            geyser = min(geysers, key=lambda u: u.pos.distance(home))
            builder = min(miners, key=lambda u: u.pos.distance(geyser.pos))
            extra.append(
                Intent(
                    kind="build",
                    type_ref=T + "refinery",
                    unit_refs=(builder.unit_ref,),
                    target=geyser.unit_ref,
                    reason="arms_refinery",
                )
            )
    factory = ready("factory")
    ports = ready("starport")
    labs = {b.building_ref: b for b in ready("barracks_tech_lab")}
    tank_labs = {b.building_ref for b in ready("factory_tech_lab")}

    def attached(b: BuildingInstance) -> str:
        return str(b.production.get("addon_ref") or "")

    def build(key: str, limit: int = 1) -> None:
        if (
            can_build
            and len(structures(key)) < limit
            and due(key)
            and not _building(scvs, key.upper().replace("_", ""))
        ):
            center = _building_center(halls[int(now // 20) % len(halls)])
            worker = min(miners, key=lambda u: u.pos.distance(center))
            extra.append(
                Intent(
                    kind="build", type_ref=T + key, unit_refs=(worker.unit_ref,), target=center, reason="arms_" + key
                )
            )

    if len(bars) >= 2 and (inf >= 4 or me.minerals >= 260):
        build("factory")
    if (
        factory
        and goal["tank"]
        and not any(attached(b) in tank_labs for b in factory)
        and not any(not _ready(b) for b in structures("factory_tech_lab"))
    ):
        # No observed add-on after the normal construction window. Allow one alternative host.
        replacement = now >= a["cooldown"].get("arms_alternate_host", float("inf"))
        if replacement and len(factory) == 1 and inf >= 12 and len(scvs) >= 18 and not config.recovery_mode:
            build("factory", 2)
        for fac in reversed(factory):
            if not attached(fac) and idle(fac) and fac.building_ref not in config.recent_addon_hosts:
                add("build", "factory_tech_lab", fac)
                break
    if len(bars) >= 2 and len(structures("barracks_tech_lab")) < (2 if inf >= 26 and len(bars) >= 4 else 1):
        available = [b for b in bars if idle(b) and b.building_ref not in config.recent_addon_hosts and not attached(b)]
        if available:
            add("build", "barracks_tech_lab", available[int(now // 10) % len(available)])
    if not danger and factory and not structures("orbital_command") and inf >= 7 and len(scvs) >= 18:
        cc = next((h for h in halls if h.type_ref == T + "command_center" and idle(h)), None)
        if cc:
            add("morph", "orbital_command", cc)

    def unit(fleet: list[BuildingInstance], kind: str, count: int, limit: int) -> None:
        pending = sum(
            kind.replace("_", "").upper() in str(q).upper() for b in fleet for q in b.production.get("queue", ())
        )
        if count + pending < limit:
            for b in fleet:
                if idle(b) and (kind != "siege_tank" or attached(b) in tank_labs):
                    add("train", kind, b)
                    break

    def upgrade() -> None:
        if danger or not labs or any(b.production.get("queue") for b in labs.values()):
            return
        for name in ("stimpack", "combat_shield"):
            if T + name not in w.upgrades:
                add("research", name, next(iter(labs.values())))
                return

    if factory:
        priority = (
            a["route"] == "T"
            and a["tank"] == 0
            or (inf >= 20 and a.get("counter") != "AIR" and a["tank"] < min(2, goal["tank"]) and a["med"] >= 1)
        )
        if priority:
            unit(factory, "siege_tank", a["tank"], goal["tank"])
        build("starport")
        if a["route"] != "T" or a["med"] == 0:
            unit(ports, "medivac", a["med"], goal["med"])
        if a["route"] in ("M", "A") or a["tank"] >= 1:
            upgrade()
        if not priority:
            unit(factory, "siege_tank", a["tank"], goal["tank"])
        if a["route"] == "T" and a["med"] > 0:
            unit(ports, "medivac", a["med"], goal["med"])
        if a["route"] not in ("M", "A") and a["tank"] < 1:
            upgrade()
        build("engineering_bay")
        if min(a["weapons"], a["armor"]) >= 1:
            build("armory")
        for bay in ready("engineering_bay"):
            level = min(a["weapons"], a["armor"]) + 1
            if not danger and level <= 3 and (level == 1 or ready("armory")):
                axis = "weapons" if a["weapons"] <= a["armor"] else "armor"
                add("research", f"infantry_{axis}_{level}", bay)
    # Reuse expansion checks and worker transfers without legacy gas spending or lab caps.
    econ = invest(w, catalog, config, []) if plan else []
    econ = [i for i in econ if i.reason in ("campaign_expand", "campaign_shift")]
    infantry = mixed_training(w, bars, labs, normal, goal["marauder"])

    infantry = [replace(i, reason="campaign_barracks") if i.type_ref == "terran/barracks" else i for i in infantry]
    if danger and inf < 10:
        return infantry + income + [i for i in extra if i.kind == "train"]
    if not danger and a.get("reserve") and inf >= 10 and not config.recovery_mode:
        first = {T + "factory", T + "starport", T + "factory_tech_lab"}
        if a["tank"] == 0:
            first.add(T + "siege_tank")
        if a["med"] == 0:
            first.add(T + "medivac")
        opening = [i for i in extra if i.type_ref in first]
        if opening:
            extra = opening + [i for i in extra if i.type_ref not in first]
            cost = catalog.resolve(str(opening[0].type_ref)).costs
            if me.minerals < int(cost["minerals"]) and me.vespene >= int(cost["vespene"]):
                return income + [i for i in normal if i.type_ref == T + "supply_depot"]
    # Save for expansion only with a field force and a safe site.
    if (
        plan.get("economy") == "EXPAND"
        and plan.get("site")
        and not plan.get("expanded")
        and not danger
        and not plan.get("expansion_expired")
        and inf >= 18
        and a.get("save_base")
        and me.minerals < 550
        and now >= plan.get("cooldown", {}).get("campaign_expand", 0)
        and not _building(scvs, "COMMANDCENTER")
        and not config.recovery_mode
        and not plan.get("prepare")
        and len(scvs) >= 18
        and len(bars) >= 2
    ):
        return income + [i for i in normal if i.type_ref == T + "supply_depot"]
    if a.get("research_window") and not config.recovery_mode and not danger and not econ:
        upgrade_order = next(
            (i for i in extra if i.kind == "research" or i.type_ref in {T + "engineering_bay", T + "armory"}), None
        )
        if upgrade_order and me.vespene >= int(catalog.resolve(str(upgrade_order.type_ref)).costs["vespene"]):
            if me.minerals < int(catalog.resolve(str(upgrade_order.type_ref)).costs["minerals"]):
                return income + [i for i in normal if i.type_ref == T + "supply_depot"]
            extra = [upgrade_order] + [i for i in extra if i is not upgrade_order]
    return econ + extra + income + infantry


def compare_routes(w: GameState, catalog: GameCatalog, config: Any, select: Any) -> list[Intent]:
    """Trace only issued orders missing from the other budget on this exact frame."""
    from planning.combined import goals

    a = {**config.arsenal, "compared": None}
    other = config.arsenal["compared"]
    actual = select(w, catalog, replace(config, arsenal=a))
    if not actual or a["route"] == other:
        return list(actual)
    count = sum(u.owner == 0 and u.type_ref in {T + "marine", T + "marauder"} for u in w.units)
    bases = sum(b.owner == 0 and b.type_ref in HALLS and _ready(b) for b in w.buildings)
    alternative = {**a, "route": other, "targets": goals(other, count, bases, a["counter"])}
    shadow = select(w, catalog, replace(config, arsenal=alternative))

    def key(i: Intent) -> tuple[Any, ...]:
        return (i.kind, i.type_ref, i.unit_refs, str(i.target))

    baseline = {key(i) for i in shadow}
    return [
        replace(i, params={**(i.params or {}), "arms_delta": True}) if key(i) not in baseline else i for i in actual
    ]


def specialize(state: GameState, catalog: GameCatalog, config: Any, candidates: list[Intent]) -> list[Intent]:
    if config.enabled and config.arsenal:
        candidates = compose(state, catalog, config, candidates)
    elif config.enabled and config.campaign:
        candidates = invest(state, catalog, config, candidates)
    elif config.enabled and config.infantry_anti_armor:
        candidates = composition_candidates(
            state, catalog, candidates, config.unavailable_unit_refs, config.recent_addon_hosts
        )
    return candidates
