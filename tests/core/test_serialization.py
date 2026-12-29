"""flow payload 序列化的直接断言（以前只能靠整条链路间接验证）。"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from core.serialization import flow_payload, projection_payload


@dataclass
class _Step:
    step_id: str
    branches: list[Any]


def _ir(initial: str, steps: list[_Step]) -> SimpleNamespace:
    return SimpleNamespace(initial_step=initial, steps=steps, edges=[])


def _strategy(sid: str, active: str, ir: Any) -> SimpleNamespace:
    return SimpleNamespace(
        active_step_id=active,
        status="RUNNING",
        step_transition_count=2,
        last_exit=None,
        observed_events=["e1", "e0"],
        ir=ir,
    )


def test_flow_graph_carries_initial_steps_and_branches() -> None:
    """驾驶舱要能回答"策略为什么在这、还能往哪走"，靠的就是这段图。"""
    steps = [_Step("formup", [SimpleNamespace(branch_id=1), SimpleNamespace(branch_id=2)])]
    executor = SimpleNamespace(strategies={"main": _strategy("main", "formup", _ir("formup", steps))})
    groups = SimpleNamespace(groups={})
    events = None
    payload = flow_payload(executor, groups, events, [])
    strategy = payload["strategies"][0]
    assert strategy["graph"]["initial_step"] == "formup"
    assert strategy["graph"]["steps"][0]["branches"] == [1, 2]


def test_group_unit_counts_survive_serialization() -> None:
    executor = SimpleNamespace(strategies={})
    groups = SimpleNamespace(
        groups={
            "g1": SimpleNamespace(group_id="g1", status="ACTIVE", unit_counts={"terran/marine": 5}, leased_units=["u1"])
        }
    )
    payload = flow_payload(executor, groups, None, [])
    assert payload["groups"][0]["unit_counts"] == {"terran/marine": 5}
    assert payload["groups"][0]["leased_units"] == ["u1"]


def test_events_are_sorted_and_indexed() -> None:
    # EventSnapshot 的真实形状是 frozenset，序列化时转成排序后的 list。
    events = SimpleNamespace(
        frame_events=frozenset(["b", "a"]),
        unit_events={"u1": frozenset(["later", "earlier"])},
        unit_damage_sources={"u1": frozenset(["z", "a"])},
    )
    payload = flow_payload(SimpleNamespace(strategies={}), SimpleNamespace(groups={}), events, [])
    assert payload["events"]["frame"] == ["a", "b"]
    assert payload["events"]["units"] == {"u1": ["earlier", "later"]}
    assert payload["events"]["damage_sources"] == {"u1": ["a", "z"]}


def test_missing_events_stay_empty_not_crashing() -> None:
    payload = flow_payload(SimpleNamespace(strategies={}), SimpleNamespace(groups={}), None, [])
    assert payload["events"] == {"frame": [], "units": {}, "damage_sources": {}}


def _fake_projection() -> SimpleNamespace:
    curves = {"minerals": [1, 2], "vespene": [3], "supply_used": [4], "supply_cap": [5]}
    events = [
        SimpleNamespace(
            kind="build_started", time=12.0, payload={"type_ref": "terran/bunker", "placement": {"x": 1, "y": 2}}
        ),
        SimpleNamespace(
            kind="build_started", time=20.0, payload={"type_ref": "terran/supply_depot", "placement": None}
        ),
        SimpleNamespace(kind="train", time=8.0, payload={}),
    ]
    return SimpleNamespace(
        curve=lambda name: curves[name],
        warnings=lambda horizon: [f"w:{horizon}"],
        events=events,
    )


def test_projection_payload_keeps_curves_and_warnings() -> None:
    payload = projection_payload(_fake_projection(), 240.0)
    assert payload["minerals"] == [1, 2]
    assert payload["vespene"] == [3]
    assert payload["supply_used"] == [4]
    assert payload["supply_cap"] == [5]
    assert payload["warnings"] == ["w:240.0"]


def test_projection_planned_buildings_drop_unknown_placements() -> None:
    """没有落点的建筑不能画——画出来等于在地图角落撒一个谎。"""
    payload = projection_payload(_fake_projection(), 240.0)
    planned = payload["planned_buildings"]
    assert len(planned) == 1
    assert planned[0]["type_ref"] == "terran/bunker"
    assert planned[0]["placement"] == {"x": 1, "y": 2}
