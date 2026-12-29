"""谓词参数缺失/来自参数时的行为（006 P1-8）。

arrived(slot, target, radius) 的 radius 常常来自策略参数；参数没配时 eval_predicate
返回 None，旧代码直接拿它比较 → TypeError，整条策略在这一帧崩掉。这里断言它返回 False。
"""

from __future__ import annotations

from typing import Any

from flow.atoms import EvaluationContext, eval_predicate
from game import BuildingInstance, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance


def _unit(ref: str, pos: tuple[float, float]) -> UnitInstance:
    return UnitInstance(unit_ref=ref, type_ref="terran/marine", owner=0, pos=Point2(*pos), hp=45.0, hp_max=45.0)


def _building(type_ref: str, progress: float) -> BuildingInstance:
    return BuildingInstance(
        building_ref="b1",
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(0, 0), 3),
        hp=1000.0,
        hp_max=1000.0,
        progress=progress,
    )


def _ctx(buildings: tuple[BuildingInstance, ...] = (), **kwargs: Any) -> EvaluationContext:
    state = GameState(
        seq=1,
        game_time=1.0,
        tick=1,
        players={0: PlayerState(player_id=0, race="terran", minerals=0, vespene=0, supply_used=1, supply_cap=15)},
        units=(_unit("a1", (30.0, 30.0)),),
        buildings=buildings,
        map_layers={},
    )
    return EvaluationContext(game_state=state, **kwargs)


def _arrived(radius: object) -> dict[str, Any]:
    """arrived(slot, target, radius) 里 target/radius 走参数，和真实策略一致。"""
    return {
        "op": "arrived",
        "args": ["alpha", {"op": "param", "args": ["target"]}, {"op": "param", "args": ["radius"]}],
    }


def test_arrived_without_a_radius_is_false_not_a_type_error() -> None:
    ctx = _ctx(groups={"alpha": ["a1"]}, params={"target": Point2(30.0, 30.0), "radius": None})
    assert eval_predicate(_arrived(None), ctx) is False


def test_arrived_still_works_with_a_radius() -> None:
    ctx = _ctx(groups={"alpha": ["a1"]}, params={"target": Point2(32.0, 30.0), "radius": 5.0})
    assert eval_predicate(_arrived(5.0), ctx) is True


def test_has_building_ready_accepts_a_parameter() -> None:
    """ready 走 eval_predicate：写成参数引用时要真的生效（此前恒为真）。"""
    ctx = _ctx(buildings=(_building("terran/barracks", 0.5),), params={"require_ready": False})
    node = {
        "op": "has_building",
        "args": ["terran/barracks", None, {"op": "param", "args": ["require_ready"]}],
    }
    assert eval_predicate(node, ctx) is True


def test_has_building_ready_filters_unfinished_buildings() -> None:
    ctx = _ctx(buildings=(_building("terran/barracks", 0.5),))
    assert eval_predicate({"op": "has_building", "args": ["terran/barracks", None, True]}, ctx) is False
    assert eval_predicate({"op": "has_building", "args": ["terran/barracks"]}, ctx) is True
