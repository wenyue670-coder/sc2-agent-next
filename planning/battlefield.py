"""Summarise observed facts only. History is per pipeline and expires in game time."""

from __future__ import annotations

from collections import Counter, deque
from math import hypot
from typing import Any

from game.state import GameState

BASE_TYPES = frozenset(
    {
        "terran/command_center",
        "terran/orbital_command",
        "terran/planetary_fortress",
        "protoss/nexus",
        "zerg/hatchery",
        "zerg/lair",
        "zerg/hive",
    }
)
WORKERS = {"terran/scv", "protoss/probe", "zerg/drone", "terran/mule"}
SUPPORT = {
    "zerg/larva",
    "zerg/egg",
    "zerg/overlord",
    "protoss/observer",
    "terran/medivac",
    "protoss/warp_prism",
    "zerg/overseer",
}
BASE_RADIUS = 24


def base_centres(state: GameState) -> list[tuple[float, float]]:
    bases = [b.placement for b in state.buildings if b.owner == 0 and b.type_ref in BASE_TYPES]
    return [((b.tl.x + b.br.x) / 2, (b.tl.y + b.br.y) / 2) for b in bases if b.tl is not None and b.br is not None]


def base_intruders(state: GameState) -> int | None:
    centres = base_centres(state)
    if not centres:
        return None
    return sum(
        u.owner > 0 and any(hypot(x - u.pos.x, y - u.pos.y) <= BASE_RADIUS for x, y in centres) for u in state.units
    )


def _counts(items: Any, limit: int = 12) -> dict[str, int]:
    return dict(Counter(items).most_common(limit))


def _describe(items: dict[str, int]) -> str:
    return "、".join(f"{k}×{n}" for k, n in items.items()) or "无"


class BattleMemory:
    def __init__(self) -> None:
        self.last_sighting: tuple[float, dict[str, int]] | None = None
        self.recent: deque[tuple[float, int, int, int]] = deque(maxlen=31)

    def observe(self, state: GameState, leased: set[str]) -> dict[str, Any]:
        now = state.game_time
        me = state.players.get(0)
        if me is None:
            return {}
        units = [u for u in state.units if u.owner == 0 and u.progress >= 1]
        army = [u for u in units if u.type_ref not in WORKERS | SUPPORT]
        enemy = _counts(u.type_ref for u in state.units if u.owner > 0)
        if enemy:
            self.last_sighting = (now, enemy)
        facts: dict[str, Any] = {
            "army": len(army),
            "near_base": base_intruders(state),
            "wounded": sum(u.hp_max > 0 and u.hp / u.hp_max < 0.5 for u in army),
            "leased": len(leased),
            "available": _counts(u.type_ref for u in units if u.unit_ref not in leased),
            "enemy": enemy,
            "enemy_structures": _counts(b.type_ref for b in state.buildings if b.owner > 0),
        }
        if not enemy and self.last_sighting:
            when, last = self.last_sighting
            if 0 <= now - when <= 60:
                facts["last_seen"] = {"seconds": round(now - when), "types": last}
        if not self.recent or now - self.recent[-1][0] >= 1:
            self.recent.append((now, me.minerals, me.vespene, len(army)))
        while self.recent and now - self.recent[0][0] > 30:
            self.recent.popleft()
        if self.recent and now - self.recent[0][0] >= 5:
            t, m, g, n = self.recent[0]
            facts["change"] = {
                "seconds": round(now - t),
                "minerals": me.minerals - m,
                "gas": me.vespene - g,
                "army": len(army) - n,
            }
        return facts


def brief(state: dict[str, Any]) -> str:
    """Only send bounded aggregates to a model. Never include map grids, unit tags or user text."""
    players = state.get("players") or {}
    me = players.get("0") or players.get(0)
    if not me or state.get("running") is False or state.get("source") in {"fake", "error"} or state.get("result"):
        return "现在没有正在进行的对局。"
    intel = state.get("battlefield") or {}
    units = [u for u in state.get("units", []) if u.get("owner") == 0 and u.get("progress", 1) >= 1]
    workers = sum(u.get("type_ref") in WORKERS for u in units)
    army = sum(u.get("type_ref") not in WORKERS | SUPPORT for u in units)
    buildings = [b for b in state.get("buildings", []) if b.get("owner") == 0]
    ready = [b for b in buildings if (b.get("progress") or 0) >= 1]
    busy = [b for b in ready if (b.get("production") or {}).get("queue")]
    used, cap = int(me.get("supply_used", 0)), int(me.get("supply_cap", 0))
    lines = [
        f"游戏 {int(state.get('game_time', 0))} 秒，{me.get('race', '未知种族')}。人口 {used}/{cap}，矿 {int(me.get('minerals', 0))}，气 {int(me.get('vespene', 0))}，农民 {workers}，兵 {army}，建筑 {len(buildings)}。",
        f"己方完工单位 {_describe(_counts(u.get('type_ref') for u in units))}，低于半血的战斗单位 {intel.get('wounded', '未知')}。玩家接管 {intel.get('leased', '未知')}。",
        f"已完工 {_describe(_counts(b.get('type_ref') for b in ready))}。有队列 {_describe(_counts(b.get('type_ref') for b in busy))}。在建 {_describe(_counts(b.get('type_ref') for b in buildings if (b.get('progress') or 0) < 1))}。",
    ]
    barracks = [b for b in ready if b.get("type_ref") == "terran/barracks"]
    if barracks:
        idle = sum(not (b.get("production") or {}).get("queue") for b in barracks)
        lines.append(f"已完工兵营 {len(barracks)} 座，其中空闲 {idle} 座。等待生产只统计本地队列，游戏中已有订单另计。")
        lines.append("训练一名枪兵需 50 矿、1 人口，耗气为 0。没有气体不妨碍枪兵增援。")
    if forecast := (state.get("forecast") or {}).get("summary"):
        lines.append("短期推演（估算，非事实）" + forecast)
    if adjustment := (state.get("forecast") or {}).get("recent_adjustment"):
        lines.append("近期自动调整 " + adjustment)
    if cap and cap - used <= 2:
        lines.append(f"人口紧张，剩余 {cap - used}。")
    if "available" in intel:
        near = intel.get("near_base")
        lines.append(
            f"当前可见敌军 {_describe(intel['enemy'])}，敌方建筑 {_describe(intel['enemy_structures'])}。基地 {BASE_RADIUS} 格内可见敌方单位 {near if near is not None else '未知'}。视野外情况未知。"
        )
        if sight := intel.get("last_seen"):
            lines.append(f"上次目击在 {sight['seconds']} 秒前，{_describe(sight['types'])}，现已不在视野内。")
        if delta := intel.get("change"):
            lines.append(
                f"近 {delta['seconds']} 秒净变化，矿 {delta['minerals']:+}，气 {delta['gas']:+}，战斗单位 {delta['army']:+}。"
            )
        lines.append(
            f"可调配 {_describe(intel['available'])}。自动运营{'开启' if intel['macro'] else '关闭'}，等待生产 {intel['waiting']}。"
        )
        for tactic in intel.get("tactics", [])[:3]:
            status = "策略执行中" if tactic["status"] == "RUNNING" else tactic["status"]
            lines.append(f"策略 {tactic['name']}，阶段 {tactic['stage']}，状态 {status}。")
    active = state.get("mission")
    if active:
        step = active["steps"][active["index"]]
        if active.get("message"):
            lines.append("最近任务反馈 " + str(active["message"])[:170])
        lines.append(
            f"最近任务 {active['status']}，第 {active['index'] + 1} 步，共 {len(active['steps'])} 步。"
            f"当前 {step['label']}，已提交 {step.get('submitted', 0)}，观察到新增 {step.get('observed', 0)}。"
        )
    return "\n".join(lines)[:1700]
