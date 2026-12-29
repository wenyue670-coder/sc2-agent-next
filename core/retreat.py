"""Physical retreat for an explicit player request, independent of plain detach."""

from core.service_context import CommandContext
from core.user_orders import submit_user_order
from game import Point2
from game.events import Intent
from runtime.orders import WORKER_TYPES, structure_center


def retreat_now(p: CommandContext, group_id: str) -> dict:
    state = p._last_enriched
    if p.port is None or state is None or p.pool is None:
        return {"ok": False, "error": "对局没在运行"}
    geometry = p.port.map_geometry or {}
    home = geometry.get("player_start_location")
    center = (float(home["x"]), float(home["y"])) if home else None
    if center is None:
        halls = [b for b in state.buildings if b.owner == 0 and "town_hall" in p.catalog.resolve(b.type_ref).roles]
        center = next((point for b in halls if (point := structure_center(b)) is not None), None)
    if center is None:
        return {"ok": False, "error": "尚未获得己方主基地位置，未发送撤退指令"}
    if p.groups is not None and group_id in p.groups.groups:
        units = p.pool.group_units(group_id)
    else:
        units = [u for u in state.units if u.owner == 0 and u.type_ref not in WORKER_TYPES]
    refs = tuple(u.unit_ref for u in units if u.unit_ref not in p.pool.user_leased)
    if not refs:
        return {"ok": False, "error": "没有可撤回的单位（玩家接管中的单位保持原指令）"}
    intent = Intent(kind="move", target=Point2(*center), unit_refs=refs, reason="user_retreat")
    submit_user_order(p, intent)
    return {
        "ok": True,
        "action": "retreat",
        "intents": 1,
        "unit_refs": list(refs),
        "message": f"已向 {len(refs)} 个单位下达返回主基地的指令",
    }
