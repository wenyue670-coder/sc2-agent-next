"""真实对局快照的共享加载器。

这些帧来自一局真的人族对局（tools/dump_snapshots.py 采集）。合成夹具只会编码作者
已经相信的东西——真实帧里的工人永远在忙、建筑带着进度、资源在涨，这些才是让分支
露馅的地方。加载逻辑此前抄在测试文件里，现在收在一处，供离线回放与宏观规划共用。
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from game.coordinates import GridPos, Placement, Point2
from game.state import BuildingInstance, GameState, PlayerState, UnitInstance

SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "real_snapshots"
# 三族各自一个文件（tools/dump_snapshots.py 按 --race 落盘）。人族那份是真机采的，
# 神族/虫族还没有——调用方要能优雅跳过，而不是把"文件不存在"当失败。
SNAPSHOT_FILES = {
    "terran": "terran_macro.json",
    "protoss": "protoss_macro.json",
    "zerg": "zerg_macro.json",
}
REAL_SNAPSHOT = SNAPSHOT_DIR / SNAPSHOT_FILES["terran"]


def unit_from(data: dict[str, Any]) -> UnitInstance:
    pos = data.get("pos") or {}
    return UnitInstance(
        unit_ref=str(data["unit_ref"]),
        type_ref=str(data["type_ref"]),
        owner=int(data.get("owner", 0)),
        pos=Point2(float(pos.get("x", 0.0)), float(pos.get("y", 0.0))),
        hp=float(data.get("hp", 1.0)),
        hp_max=float(data.get("hp_max", 1.0)) or 1.0,
        progress=float(data.get("progress", 1.0)),
        orders=tuple(data.get("orders") or ()),
    )


def building_from(data: dict[str, Any]) -> BuildingInstance:
    placement = data.get("placement") or {}
    tl = placement.get("tl") or {"x": 0, "y": 0}
    return BuildingInstance(
        building_ref=str(data["building_ref"]),
        type_ref=str(data["type_ref"]),
        owner=int(data.get("owner", 0)),
        placement=Placement.explicit(GridPos(int(tl["x"]), int(tl["y"])), int(placement.get("size", 1) or 1)),
        hp=float(data.get("hp", 1.0)),
        hp_max=float(data.get("hp_max", 1.0)) or 1.0,
        progress=float(data.get("progress", 1.0)),
        production=data.get("production") or {},
    )


def state_from(payload: dict[str, Any]) -> GameState:
    players = {
        int(pid): PlayerState(
            player_id=int(pid),
            race=str(p.get("race", "terran")),
            minerals=int(p.get("minerals", 0)),
            vespene=int(p.get("vespene", 0)),
            supply_used=int(p.get("supply_used", 0)),
            supply_cap=int(p.get("supply_cap", 0)),
        )
        for pid, p in (payload.get("players") or {}).items()
    }
    return GameState(
        seq=int(payload.get("seq", 0)),
        game_time=float(payload.get("game_time", 0.0)),
        tick=int(payload.get("tick", 0)),
        players=players,
        units=tuple(unit_from(u) for u in payload.get("units") or ()),
        buildings=tuple(building_from(b) for b in payload.get("buildings") or ()),
        map_layers={},
    )


def real_frames(race: str = "terran") -> list[GameState]:
    """整局录下来的帧，按时间顺序。文件缺失时返回空表，由调用方决定跳过。

    神族/虫族的真实帧还没采集（需要真机 + tools/dump_snapshots.py --race protoss/zerg），
    所以这两族目前会返回空表——离线测试里用的是从人族帧改出来的合成态，并且如实标注。
    """
    path = SNAPSHOT_DIR / SNAPSHOT_FILES.get(race, SNAPSHOT_FILES["terran"])
    if not path.exists():
        return []
    return [state_from(payload) for payload in json.loads(path.read_text(encoding="utf-8"))]


def with_resources(state: GameState, *, minerals: int | None = None, vespene: int | None = None) -> GameState:
    """把真实帧改成"钱够/钱不够"的样子，其余一切保持真实。

    比凭空造一个状态好：单位仍然在忙、建筑仍然带着真实进度与坐标，只有钱是设定的。
    """
    player = state.players.get(0)
    if player is None:
        return state
    updated = replace(
        player,
        minerals=player.minerals if minerals is None else minerals,
        vespene=player.vespene if vespene is None else vespene,
    )
    return replace(state, players={**state.players, 0: updated})
