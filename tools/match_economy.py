"""Match-only economy observations. Submitted requests are not completion events."""

from collections import Counter
from typing import Any


def economy(raw: Any) -> dict[str, Any]:
    me = raw.players[0]
    units = [u for u in raw.units if u.owner == 0]
    workers = [u for u in units if u.type_ref == "terran/scv"]
    buildings = [b for b in raw.buildings if b.owner == 0]
    ready = [b for b in buildings if b.progress is None or b.progress >= 1]
    minerals = {u.unit_ref: u.pos for u in raw.units if u.owner == -1 and u.type_ref == "neutral/mineral_field"}
    bases = []
    for b in buildings:
        center = b.placement.center
        if (
            b.type_ref not in {"terran/command_center", "terran/orbital_command", "terran/planetary_fortress"}
            or center is None
        ):
            continue
        patches = {tag for tag, p in minerals.items() if p.distance(center) <= 12}
        gathering = sum(
            any(
                "HARVEST" in str(o.get("ability", "")) and str(o.get("target_tag", o.get("target"))) in patches
                for o in u.orders
            )
            for u in workers
            if u.pos.distance(center) <= 14
        )
        bases.append(
            dict(
                pos=list(center),
                progress=b.progress,
                hp=b.hp,
                patches=len(patches),
                gathering=gathering,
                nearby=sum(u.pos.distance(center) <= 12 for u in workers),
                assigned=b.assigned_harvesters,
            )
        )
    return dict(
        bank=me.minerals,
        gas=me.vespene,
        collected=me.collected_minerals,
        collected_gas=me.collected_vespene,
        used=me.supply_used,
        cap=me.supply_cap,
        workers=len(workers),
        bases=bases,
        marines=sum(u.type_ref == "terran/marine" for u in units),
        marauders=sum(u.type_ref == "terran/marauder" for u in units),
        ready=dict(Counter(b.type_ref.split("/")[-1] for b in ready)),
        started=dict(Counter(b.type_ref.split("/")[-1] for b in buildings)),
        upgrades=sorted(raw.upgrades),
        queues=[(b.type_ref, b.production.get("queue")) for b in buildings if b.production.get("queue")],
        enemy=dict(Counter(u.type_ref for u in raw.units if u.owner > 0)),
    )
