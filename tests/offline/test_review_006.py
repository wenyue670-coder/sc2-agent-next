"""006 独立审查的两条 P0 的离线复现：研究必崩 + 排队数量被去重吞。

这两条都是"测试全绿、玩家必踩"的缺陷，所以先用测试把话钉死：

- P0-2：research_now 走到展示行时调用 self.catalog.get(...)，而 GameCatalog 只有
  unit()/building()/upgrade()/resolve()。旧用例从没让 research_intents 非空，
  718 个测试因此一直是绿的。这里断言的是"研究指令能拿到中文名并回话"。
- P0-3：_enqueue_macro 的去重键不含数量，同一个键排 n 次会塌成 1 条。既有
  test_count_survives_the_whole_chain 断言的是 result["queued_extra"]（"打算排几个"），
  不是队列里真正还能执行几次，所以它对这条 bug 是盲的。

队列自身的数量守恒在 tests/core/test_macro_queue.py；这里只走真实链路。
"""

from __future__ import annotations

from agent.router import IntentRouter
from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import BuildingInstance, GameState, GridPos, Placement, PlayerState, Point2, UnitInstance
from tests.support.fake_port import RecordingPort

ROUTER = IntentRouter()


def _unit(ref: str, type_ref: str) -> UnitInstance:
    return UnitInstance(unit_ref=ref, type_ref=type_ref, owner=0, pos=Point2(30.0, 30.0), hp=45.0, hp_max=45.0)


def _building(ref: str, type_ref: str, slot: int = 0) -> BuildingInstance:
    return BuildingInstance(
        building_ref=ref,
        type_ref=type_ref,
        owner=0,
        placement=Placement.explicit(GridPos(slot * 8, 0), 5),
        hp=500.0,
        hp_max=500.0,
        progress=1.0,
    )


def _state(
    units: tuple[UnitInstance, ...] = (),
    buildings: tuple[BuildingInstance, ...] = (),
    minerals: int = 1000,
    vespene: int = 1000,
    supply_used: int = 1,
    supply_cap: int = 15,
    game_time: float = 30.0,
    upgrades: tuple[str, ...] = (),
) -> GameState:
    return GameState(
        seq=1,
        game_time=game_time,
        tick=1,
        players={
            0: PlayerState(
                player_id=0,
                race="terran",
                minerals=minerals,
                vespene=vespene,
                supply_used=supply_used,
                supply_cap=supply_cap,
            )
        },
        units=units,
        buildings=buildings,
        map_layers={},
        upgrades=upgrades,
    )


def offline(state: GameState) -> tuple[LivePipeline, RecordingPort]:
    pipeline = LivePipeline(config=LivePipelineConfig(race="terran", group_type_ref="terran/scv", strategy_ref=None))
    port = RecordingPort()
    pipeline.port = port  # type: ignore[assignment]
    pipeline._last_enriched = state
    return pipeline, port


def _barracks_state() -> GameState:
    return _state(units=(_unit("scv1", "terran/scv"),), buildings=(_building("bar1", "terran/barracks"),))


# ---- P0-2：研究科技必崩在展示行 ---------------------------------------------------


def test_research_now_answers_with_the_upgrade_name() -> None:
    pipeline, port = offline(_barracks_state())
    result = pipeline.research_now()
    assert result["ok"] is True, result
    assert result["upgrade"] == "terran/stimpack"
    assert "兴奋剂" in result["message"], result["message"]
    assert port.type_refs("research") == ["terran/stimpack"]


def test_research_sentence_from_the_router_does_not_crash() -> None:
    pipeline, _ = offline(_barracks_state())
    routed = ROUTER.route("研究兴奋剂")
    assert routed.get("action") == "runtime_op", routed
    result = pipeline.runtime_handler(routed["op_payload"])
    assert result["ok"] is True, result
    assert "兴奋剂" in result["message"], result["message"]


def test_research_already_done_is_reported_not_queued() -> None:
    """守卫的守卫：科技已研究完时应当明确说"研究不了"，而不是崩在展示行。"""
    pipeline, port = offline(
        _state(
            units=(_unit("scv1", "terran/scv"),),
            buildings=(_building("bar1", "terran/barracks"),),
            upgrades=("terran/stimpack",),
        )
    )
    result = pipeline.research_now()
    assert result["ok"] is False, result
    assert port.of_kind("research") == []


# ---- P0-3：排队数量被去重吞掉 -----------------------------------------------------


def test_queued_trains_keep_the_requested_count() -> None:
    """一座兵营要三个机枪兵：另外两个必须真的留在队列里。"""
    pipeline, _ = offline(_barracks_state())
    result = pipeline.train_unit_now("terran/marine", 3)
    assert result["ok"] is True, result
    assert result["queued_extra"] == 2, result
    assert pipeline._macro_queue.total() == 2, pipeline._macro_queue.entries()


def test_queued_builds_keep_the_requested_count() -> None:
    """一座兵营在手还要三座：多出来的两座必须留在队列里。"""
    pipeline, _ = offline(
        _state(
            units=(_unit("scv1", "terran/scv"),),
            buildings=(
                _building("cc1", "terran/command_center"),
                _building("bar1", "terran/barracks", 1),
                _building("depot1", "terran/supply_depot", 2),
            ),
        )
    )
    result = pipeline.build_production_now(3)
    assert result["ok"] is True, result
    assert result["queued_extra"] == 2, result
    assert pipeline._macro_queue.total() == 2, pipeline._macro_queue.entries()


def test_draining_the_queue_executes_the_requested_total() -> None:
    """把队列跑空：一座兵营 + 队列 = 三个机枪兵，一个都不能少。

    每帧只发得出一条训练单，余量留在队列里，所以要跑到队列为空再数总数。
    """
    pipeline, port = offline(_barracks_state())
    pipeline.train_unit_now("terran/marine", 3)
    pipeline._try_pending_macro()
    assert len(port.of_kind("train")) == 1  # 同一份观察不能重复占用兵营
    for _ in range(10):
        pipeline._last_enriched = _barracks_state()
        pipeline._try_pending_macro()
        if not pipeline._macro_queue:
            break
    assert len(pipeline._macro_queue) == 0, pipeline._macro_queue.entries()
    assert len(port.of_kind("train")) == 3, port.type_refs("train")
