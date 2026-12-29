"""训练决策的单元测试：不需要 LivePipeline，也不需要游戏。

这段判断此前长在 1438 行的 live_pipeline 里，唯一的验证方式是开一局。抽成纯函数后，
今晚在真机上一局一局试出来的那串优先级，可以在毫秒内钉死。
"""

from __future__ import annotations

import pytest

from game.catalog import GameCatalog
from game.state import GameState
from runtime.orders import plan_attack_move, plan_scout, plan_structure, plan_training
from tests.support.snapshots import real_frames, with_resources

CATALOG = GameCatalog.load_all()


@pytest.fixture(scope="module")
def frame() -> GameState:
    frames = real_frames()
    if not frames:
        pytest.skip("没有采集到的真实快照")
    return with_resources(frames[-1], minerals=3000, vespene=3000)


def test_unknown_unit_is_named_not_swallowed(frame: GameState) -> None:
    plan = plan_training(CATALOG, frame, "terran/不存在的兵")
    assert plan.kind == "unknown"
    assert "unknown unit" in plan.error


def test_ready_unit_is_trained_right_away(frame: GameState) -> None:
    """现场有兵营、钱够、人口够：直接下单。"""
    plan = plan_training(CATALOG, frame, "terran/marine")
    assert plan.kind == "train"
    assert plan.producer_refs, "应当挑出一个空闲兵营"


def test_batch_is_split_between_training_and_queue(frame: GameState) -> None:
    """只有一个兵营时要 3 个：训练 1、排队 2，而不是把数量砍成 1。"""
    plan = plan_training(CATALOG, frame, "terran/marine", count=3)
    assert plan.kind == "train"
    assert plan.count == 3
    assert len(plan.producer_refs) < plan.count
    assert "另外" in plan.message


def test_prerequisites_come_before_the_unit(frame: GameState) -> None:
    """造女妖：现场只有兵营，缺的是一整条链，而不是"排队等等"。"""
    plan = plan_training(CATALOG, frame, "terran/banshee")
    assert plan.kind == "prerequisite"
    assert plan.missing[0] == "terran/factory"
    assert "还缺" in plan.message


def test_money_is_checked_before_capacity(frame: GameState) -> None:
    """钱不够时不该回"好的"——这是这套系统最贵的毛病。"""
    poor = with_resources(frame, minerals=5, vespene=0)
    plan = plan_training(CATALOG, poor, "terran/marine")
    assert plan.kind == "unaffordable"
    assert "资源还不够" in plan.message


def test_supply_block_is_reported_as_supply(frame: GameState) -> None:
    """人口卡住是玩家在游戏里看到的红字，日志里也要有。"""
    from dataclasses import replace

    player = frame.players[0]
    capped = replace(frame, players={**frame.players, 0: replace(player, supply_used=42, supply_cap=42)})
    plan = plan_training(CATALOG, capped, "terran/marine")
    assert plan.kind == "supply"
    assert "人口卡住" in plan.message


def test_morph_units_report_their_mother(frame: GameState) -> None:
    """毒爆虫不能"造"，只能由跳虫变态——母体不是建筑，不能拿去盖。"""
    zerg = with_resources(frame, minerals=3000, vespene=3000)
    plan = plan_training(CATALOG, zerg, "zerg/baneling")
    # 人族现场当然没有虫族建筑，所以先报前置；这里验的是"不会把跳虫当建筑"。
    assert plan.kind == "prerequisite"
    assert all(not ref.endswith("zergling") for ref in plan.missing), plan.missing


def test_the_order_of_checks_is_the_lesson_list(frame: GameState) -> None:
    """前置先于资源：钱不够但前置也缺时，先说缺什么建筑（否则玩家会去攒一笔白攒的钱）。"""
    poor = with_resources(frame, minerals=0, vespene=0)
    plan = plan_training(CATALOG, poor, "terran/banshee")
    assert plan.kind == "prerequisite"


# --- 建造 / 侦察 / 压上：和训练同构的"决定"，同样可以离线钉死 ---------------------

ENEMY_STARTS = [{"x": 142.5, "y": 33.5}]


def test_two_structures_never_share_a_spot(frame: GameState) -> None:
    """真机上"造两个地堡"只建出一座：两条意图指向同一个格子，SC2 静默丢掉第二条。"""
    plan = plan_structure(CATALOG, frame, "terran/command_center", "terran/bunker", count=2)
    assert plan.ok
    assert len(plan.targets) == 2
    assert plan.targets[0] != plan.targets[1]
    assert len(plan.worker_refs) == 2


def test_structure_batch_is_capped(frame: GameState) -> None:
    """一次要 99 座不是玩家的本意，也会把农民全占住。"""
    plan = plan_structure(CATALOG, frame, "terran/command_center", "terran/bunker", count=99)
    assert plan.ok
    assert len(plan.targets) == 4


def test_unknown_structure_is_named(frame: GameState) -> None:
    plan = plan_structure(CATALOG, frame, "terran/command_center", "terran/不存在的楼")
    assert not plan.ok
    assert "目录里没有" in plan.error


def test_scout_prefers_an_idle_worker(frame: GameState) -> None:
    plan = plan_scout(frame, ENEMY_STARTS)
    assert plan.ok
    assert len(plan.unit_refs) == 1
    assert plan.target == (142.5, 33.5)


def test_scout_without_a_known_enemy_start_says_so(frame: GameState) -> None:
    plan = plan_scout(frame, [])
    assert not plan.ok
    assert "出生点" in plan.error


def test_attack_move_takes_every_soldier_and_no_worker(frame: GameState) -> None:
    """八连败的根因：这一步从来没发生过。"""
    plan = plan_attack_move(frame, ENEMY_STARTS)
    assert plan.ok
    soldiers = [u for u in frame.units if u.owner == 0 and u.type_ref != "terran/scv"]
    assert len(plan.unit_refs) == len(soldiers)
    assert plan.target == (142.5, 33.5)


def test_attack_move_without_an_army_says_so() -> None:
    from dataclasses import replace

    frames = real_frames()
    if not frames:
        pytest.skip("没有采集到的真实快照")
    workers_only = replace(frames[0], units=tuple(u for u in frames[0].units if u.type_ref == "terran/scv"))
    plan = plan_attack_move(workers_only, ENEMY_STARTS)
    assert not plan.ok
    assert "作战单位" in plan.error


# --- 三族覆盖：人族用真实帧，神族/虫族用从真实帧改出来的合成态 -------------------
#
# 诚实标注：下面两族的建筑与单位是合成的（真实快照只采到人族那一局）。
# 它们验的是"决定"这一层的分支，不是真实世界的物理——真实帧要等下次真机采集。


def _synthetic(race: str, buildings: list[tuple[str, str]], units: list[tuple[str, str]]) -> GameState:
    from dataclasses import replace

    from game.coordinates import GridPos, Placement, Point2
    from game.state import BuildingInstance, PlayerState, UnitInstance

    frames = real_frames()
    if not frames:
        pytest.skip("没有采集到的真实快照")
    base = frames[-1]
    return replace(
        base,
        players={0: PlayerState(player_id=0, race=race, minerals=3000, vespene=3000, supply_used=20, supply_cap=100)},
        buildings=tuple(
            BuildingInstance(
                building_ref=ref,
                type_ref=type_ref,
                owner=0,
                placement=Placement.explicit(GridPos(30 + 4 * i, 30), 3),
                hp=1.0,
                hp_max=1.0,
                progress=1.0,
                production={},
            )
            for i, (ref, type_ref) in enumerate(buildings)
        ),
        units=tuple(
            UnitInstance(
                unit_ref=ref,
                type_ref=type_ref,
                owner=0,
                pos=Point2(32.0 + i, 32.0),
                hp=1.0,
                hp_max=1.0,
                progress=1.0,
                orders=(),
            )
            for i, (ref, type_ref) in enumerate(units)
        ),
    )


def test_protoss_gateway_unit_is_ready_when_its_tech_exists() -> None:
    state = _synthetic(
        "protoss",
        [
            ("n1", "protoss/nexus"),
            ("p1", "protoss/pylon"),
            ("g1", "protoss/gateway"),
            ("c1", "protoss/cybernetics_core"),
        ],
        [("w1", "protoss/probe")],
    )
    plan = plan_training(CATALOG, state, "protoss/stalker")
    assert plan.kind == "train"
    assert plan.producer_refs == ("g1",)


def test_protoss_carrier_reports_the_whole_chain() -> None:
    state = _synthetic("protoss", [("n1", "protoss/nexus"), ("p1", "protoss/pylon")], [("w1", "protoss/probe")])
    plan = plan_training(CATALOG, state, "protoss/carrier")
    assert plan.kind == "prerequisite"
    assert plan.missing[0] == "protoss/gateway"
    assert "舰队航标" in plan.message


def test_zerg_larva_unit_uses_the_hatchery_as_producer() -> None:
    state = _synthetic(
        "zerg",
        [("h1", "zerg/hatchery"), ("s1", "zerg/spawning_pool")],
        [("d1", "zerg/drone")],
    )
    plan = plan_training(CATALOG, state, "zerg/zergling")
    assert plan.kind == "train"
    assert plan.producer_refs == ("h1",)


def test_zerg_mutalisk_wants_lair_then_spire() -> None:
    state = _synthetic("zerg", [("h1", "zerg/hatchery"), ("s1", "zerg/spawning_pool")], [("d1", "zerg/drone")])
    plan = plan_training(CATALOG, state, "zerg/mutalisk")
    assert plan.kind == "prerequisite"
    assert plan.missing == ("zerg/lair", "zerg/spire")


def test_zerg_baneling_asks_for_a_zergling_not_a_building() -> None:
    """母体是单位：拿去当建筑盖，真机上就是"说了好的、什么也没发生"。"""
    state = _synthetic(
        "zerg",
        [("h1", "zerg/hatchery"), ("s1", "zerg/spawning_pool"), ("b1", "zerg/baneling_nest")],
        [("d1", "zerg/drone"), ("z1", "zerg/zergling")],
    )
    plan = plan_training(CATALOG, state, "zerg/baneling")
    assert plan.kind == "morph"
    assert plan.mother_ref == "zerg/zergling"
    assert plan.mother_needed == 1


def test_protoss_archon_needs_two_templars() -> None:
    state = _synthetic(
        "protoss",
        [
            ("n1", "protoss/nexus"),
            ("p1", "protoss/pylon"),
            ("g1", "protoss/gateway"),
            ("c1", "protoss/cybernetics_core"),
            ("t1", "protoss/twilight_council"),
            ("a1", "protoss/templar_archives"),
        ],
        [("w1", "protoss/probe"), ("h1", "protoss/high_templar")],
    )
    plan = plan_training(CATALOG, state, "protoss/archon")
    assert plan.kind == "morph"
    assert plan.mother_needed == 2
