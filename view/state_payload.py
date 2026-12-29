"""只读视图层：把引擎状态组装成驾驶舱要读的 payload。

参考项目有独立的 view/ 层（adapt/alerts/observe/schema……），本项目的对应物
此前散在 core/live_pipeline.py（组装）与 browser/static/format.js（纯函数）。
这里把"组装"这一半独立出来：view 只读输入，产出 dict，不持有任何状态，
也不 import 驱动。前后端契约（browser 侧的 STATE_CONTRACT）锁它的输出形状。
"""

from __future__ import annotations

from typing import Any

from game.state import BuildingInstance, RawGameState, UnitInstance


def assemble_state_payload(
    raw_payload: dict[str, Any],
    flow: dict[str, Any],
    clusters: dict[str, list[dict[str, float]]],
    result: str | None,
    derived_layers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把一帧的各个来源拼成 /api/state 的完整负载。

    派生图层（power / addon_attachment）是全零网格时不进负载——每秒为
    什么都不画的开关传输 28000 个零，比开关没有数据更糟（005 U9）。
    """
    payload = dict(raw_payload)
    # 对局裁决：驾驶舱和玩家侧可以用它回答"这局到底赢了没有"——它曾经被
    # run_game 的返回值一起丢掉。键恒存在（未裁决时是 None）：STATE_CONTRACT
    # 把 result 列为必需，运行时校验 missingStateFields 会查它，缺席会被当
    # 成契约漂移告警——所以"没有结果"也要显式写出来，而不是让键消失。
    payload["result"] = result
    for layer_id, layer in (derived_layers or {}).items():
        if not layer or not any(any(row) for row in layer.cells):
            continue
        payload.setdefault("map_layers", {})[layer_id] = {
            "width": layer.width,
            "height": layer.height,
            "cells": [list(row) for row in layer.cells],
        }
    payload["clusters"] = clusters
    payload["flow"] = flow
    return payload


def raw_state_to_payload(raw: RawGameState) -> dict[str, Any]:
    """Serialize RawGameState to a JSON-friendly dict for API/process transfer."""
    from dataclasses import asdict

    def unit_payload(u: UnitInstance) -> dict[str, Any]:
        return {
            "unit_ref": u.unit_ref,
            "type_ref": u.type_ref,
            "owner": u.owner,
            "pos": {"x": u.pos.x, "y": u.pos.y},
            "hp": u.hp,
            "hp_max": u.hp_max,
            "progress": u.progress,
            "production": dict(u.production),
            "flags": list(u.flags),
            "orders": list(u.orders),
            **({"combat": asdict(u.combat)} if u.combat is not None else {}),
        }

    def building_payload(b: BuildingInstance) -> dict[str, Any]:
        placement = b.placement
        tl = placement.tl
        br = placement.br
        assert tl is not None and br is not None
        return {
            "building_ref": b.building_ref,
            "type_ref": b.type_ref,
            "owner": b.owner,
            "placement": {
                "kind": placement.kind,
                "tl": {"x": tl.x, "y": tl.y},
                "br": {"x": br.x, "y": br.y},
                "size": placement.size,
            },
            "hp": b.hp,
            "hp_max": b.hp_max,
            "progress": b.progress,
            "production": dict(b.production),
            "flags": list(b.flags),
            "assigned_harvesters": b.assigned_harvesters,
            "ideal_harvesters": b.ideal_harvesters,
            **({"combat": asdict(b.combat)} if b.combat is not None else {}),
        }

    return {
        "running": True,
        "seq": raw.seq,
        "game_time": raw.game_time,
        "tick": raw.tick,
        "players": {str(k): asdict(v) for k, v in raw.players.items()},
        "units": [unit_payload(u) for u in raw.units],
        "buildings": [building_payload(b) for b in raw.buildings],
        "upgrades": list(raw.upgrades),
        "map_layers": {
            layer_id: {
                "width": layer.width,
                "height": layer.height,
                "cells": [list(row) for row in layer.cells],
            }
            for layer_id, layer in raw.map_layers.items()
        },
    }
