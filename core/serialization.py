"""把执行器与兵权组的运行时状态，序列化成驾驶舱要读的那份 payload。

这段原本长在 _on_raw_state_locked 中间，与游戏线程、锁、事件派生缠在一起，
唯一验证方式是整条链路跑起来。它其实是纯的：输入执行器/兵权组/本帧事件，
输出 dict——所以抽出来，用真实快照帧就能断言。

其中 flow 面板的 graph 部分尤其值得单测：驾驶舱要靠它回答"策略为什么走到这一步、
还能往哪走"，而此前它只能显示当前步骤。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# 驾驶舱每秒轮询一次 /api/history 并把每个点都画出来，所以序列必须封顶：一局 20 分钟
# @22fps 是 26400 点/条，实测序列化出来 1.73 MB，且随对局时长线性增长。
HISTORY_MAX_POINTS = 600

# Known limits that are true for every projection (ADR-0036).  They are static statements,
# not per-run warnings: the model is wrong the same way in every game, and the reader should
# see that next to the curve instead of trusting a confident-looking number.
MODEL_LIMITS = (
    "未建模：矿点距离与采集饱和曲线",
    "未建模：反应堆/多列并行生产",
    "未建模：星灵时空加速与虫族女王注卵",
)


def _downsample(values: list[Any], max_points: int) -> list[Any]:
    """均匀抽样，首尾点必留——曲线形状不变，点数封顶。"""
    if max_points < 2 or len(values) <= max_points:
        return list(values)
    step = (len(values) - 1) / (max_points - 1)
    return [values[round(index * step)] for index in range(max_points)]


def history_payload(history: Mapping[str, list[Any]], max_points: int = HISTORY_MAX_POINTS) -> dict[str, list[Any]]:
    """资源曲线的一份拷贝，抽稀到 max_points 以内。"""
    return {key: _downsample(values, max_points) for key, values in history.items()}


def flow_payload(executor: Any, groups: Any, events: Any, actions: list[dict[str, Any]]) -> dict[str, Any]:
    """executor.strategies / groups.groups / 本帧事件 -> 驾驶舱 flow payload。"""
    strategies = []
    for sid, state in (executor.strategies or {}).items():
        strategies.append(
            {
                "instance_id": sid,
                "active_step": state.active_step_id,
                "status": state.status,
                "step_transition_count": state.step_transition_count,
                # Actions are attributed by instance_id; keep the list shape the frontend
                # consumes (it renders last_actions as an array) and filter per strategy.
                "last_actions": [action for action in actions if action.get("instance_id") in (None, sid)],
                "last_exit": state.last_exit,
                "decision": getattr(state, "variables", {}).get("_battle", {}).get("decision"),
                "observed_events": sorted(state.observed_events),
                # 编译后的图：驾驶舱靠它显示存在哪些分支、策略上一次走了哪条——
                # 没有它，Flow 面板只能显示"当前在哪一步"，永远说不出为什么。
                "graph": {
                    "initial_step": state.ir.initial_step,
                    "steps": [
                        {"step_id": step.step_id, "branches": [b.branch_id for b in step.branches]}
                        for step in state.ir.steps
                    ],
                    "edges": [
                        {
                            "from": edge.get("from"),
                            "to": edge.get("to"),
                            "kind": edge.get("kind"),
                            "reason": edge.get("reason"),
                        }
                        for edge in state.ir.edges
                    ],
                },
            }
        )

    groups = [
        {
            "group_id": gs.group_id,
            "status": gs.status,
            "unit_counts": gs.unit_counts,
            "leased_units": gs.leased_units,
        }
        for gs in (groups.groups or {}).values()
    ]

    return {
        "strategies": strategies,
        "groups": groups,
        "events": {
            "frame": sorted(events.frame_events) if events else [],
            "units": {ref: sorted(names) for ref, names in events.unit_events.items()} if events else {},
            "damage_sources": (
                {ref: sorted(names) for ref, names in events.unit_damage_sources.items()} if events else {}
            ),
        },
    }


def projection_payload(proj: Any, horizon: float, assumptions: Sequence[str] = ()) -> dict[str, Any]:
    """投影结果 -> 驾驶舱要读的那份 dict。纯转换，单独测试。

    从 _maybe_recompute_projection 里抽出来：曲线、警告、计划建造点三样东西的组装
    与调度（多久算一次、失败了怎么办）无关。

    ``assumptions``（T23）说明这份投影假设了什么：由后端按运营开关生成，前端只展示，
    不重算政策或经济。缺省为空序列，旧的 ``projection_payload(proj, horizon)`` 调用
    保持兼容。
    """
    return {
        "minerals": proj.curve("minerals"),
        "vespene": proj.curve("vespene"),
        "supply_used": proj.curve("supply_used"),
        "supply_cap": proj.curve("supply_cap"),
        # 警告以前是算出来就扔掉的：供给卡点与具名模型缺口（ADR-0036）恰恰是玩家
        # 信任一条曲线之前最需要读的东西。
        "warnings": proj.warnings(horizon=horizon),
        # 与 warnings 不同：这是"每次投影都成立的已知偏差"，不依赖本局状态。
        "model_limits": list(MODEL_LIMITS),
        # 投影假设（T23）：这份推演到底代表什么、不代表什么，必须随 payload 一起展示。
        "assumptions": list(assumptions),
        # 计划建造点：地图用它画"未来建筑"。没有落点的（0,0）不能画——画出来等于
        # 撒一个关于地图真实角落的谎。
        "planned_buildings": [
            {
                "time": event.time,
                "type_ref": event.payload.get("type_ref"),
                "placement": event.payload.get("placement"),
            }
            for event in proj.events
            if event.kind == "build_started" and event.payload.get("placement")
        ][:24],
    }
