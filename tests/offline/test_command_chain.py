"""离线回放：一句中文指令走完整条链，只差 SC2 本身。

链路是 IntentRouter（真的）→ op_payload（真的）→ LivePipeline（真的）→ Intent（真的），
端口换成记录器。今晚在真机上花了六局才定位的几类缺陷，在这里都是毫秒级：
数量被吞、多座建筑落点重叠、前置条件没补、资源不够却回"好的"。

这不能替代真机——能力 id 对不对、SC2 收不收，只有真机知道。它替代的是
"为了看一眼意图对不对而开一局游戏"。
"""

from __future__ import annotations

import pytest

from agent.router import IntentRouter
from core.live_pipeline import LivePipeline, LivePipelineConfig
from game.state import GameState
from tests.support.fake_port import ENEMY_START, RecordingPort
from tests.support.snapshots import real_frames, with_resources

ROUTER = IntentRouter()


@pytest.fixture(scope="module")
def late_frame() -> GameState:
    """一局真实人族对局第 400 秒：2 基地 / 1 兵营 / 2 补给站 / 20 农民 / 8 枪兵。"""
    frames = real_frames()
    if not frames:
        pytest.skip("没有采集到的真实快照；先跑 tools/dump_snapshots.py")
    return frames[-1]


def offline(state: GameState) -> tuple[LivePipeline, RecordingPort]:
    pipeline = LivePipeline(config=LivePipelineConfig(strategy_ref=None))
    port = RecordingPort()
    pipeline.port = port  # type: ignore[assignment]
    pipeline._last_enriched = state
    return pipeline, port


def say(pipeline: LivePipeline, sentence: str) -> dict:
    """走真实路由：一句话 -> op_payload -> 执行层。"""
    routed = ROUTER.route(sentence)
    assert routed.get("action") == "runtime_op", f"{sentence} 没有被路由成可执行指令：{routed}"
    return pipeline.runtime_handler(routed["op_payload"])


def test_the_fixture_is_a_real_mid_game_frame(late_frame: GameState) -> None:
    """守卫的守卫：夹具退化了，下面每条断言都不值钱。"""
    own_buildings = [b for b in late_frame.buildings if b.owner == 0]
    own_units = [u for u in late_frame.units if u.owner == 0]
    assert {b.type_ref for b in own_buildings} >= {"terran/command_center", "terran/barracks"}
    assert len(own_units) >= 20
    assert any(u.orders for u in own_units), "真实帧里应当有正在忙的单位"


def test_count_survives_the_whole_chain(late_frame: GameState) -> None:
    """造三个机枪兵：数量此前在执行层被悄悄砍成 1。"""
    pipeline, port = offline(late_frame)
    result = say(pipeline, "造三个机枪兵")
    assert result["ok"] is True
    trained = port.type_refs("train")
    queued = int(result.get("queued_extra", 0))
    assert trained.count("terran/marine") + queued == 3, result


def test_structure_command_builds_that_structure(late_frame: GameState) -> None:
    """造一个工程站：此前只有兵营与星港两个特例，这句话会掉进闲聊兜底。"""
    pipeline, port = offline(late_frame)
    result = say(pipeline, "造一个工程站")
    assert result["ok"] is True
    assert port.type_refs("build") == ["terran/engineering_bay"]


def test_two_structures_do_not_share_one_spot(late_frame: GameState) -> None:
    """造两个地堡：真机上只建出一座，因为两条意图指向同一个格子。"""
    pipeline, port = offline(late_frame)
    say(pipeline, "造两个地堡")
    targets = port.targets("build")
    assert len(targets) == 2, targets
    assert targets[0] != targets[1], f"两座建筑落在同一点：{targets}"


def test_missing_prerequisites_are_built_before_the_unit(late_frame: GameState) -> None:
    """造女妖：现场只有兵营，应当先去补重工厂，而不是把训练指令永远排队。"""
    pipeline, port = offline(with_resources(late_frame, minerals=2000, vespene=2000))
    result = say(pipeline, "造女妖")
    assert result.get("queued") is True
    assert "还缺" in result["message"], result["message"]
    assert port.type_refs("build") == ["terran/factory"], port.type_refs("build")
    assert port.of_kind("train") == [], "前置没齐就不该下训练单"


def test_unaffordable_orders_say_so_instead_of_ok(late_frame: GameState) -> None:
    """资源不够时回一句"好的"、游戏里什么也不发生，是这套系统最贵的毛病。"""
    pipeline, port = offline(with_resources(late_frame, minerals=10, vespene=0))
    result = say(pipeline, "造三个机枪兵")
    assert "资源还不够" in result["message"], result
    assert port.submitted == []


def test_scout_sends_a_worker_to_the_enemy_start(late_frame: GameState) -> None:
    """侦察此前是个只回字符串 look 的空动作。"""
    pipeline, port = offline(late_frame)
    say(pipeline, "侦察")
    assert port.targets("move") == [(ENEMY_START["x"], ENEMY_START["y"])]
    assert len(port.of_kind("move")[0].unit_refs) == 1


def test_attack_move_sends_every_soldier_at_the_enemy_start(late_frame: GameState) -> None:
    """八连败的根因：兵从来没往敌方出生点走过。"""
    pipeline, port = offline(late_frame)
    result = pipeline.runtime_handler({"op": "macro_command", "command": "attack_move"})
    assert result["ok"] is True
    assert port.targets("attack") == [(ENEMY_START["x"], ENEMY_START["y"])]
    soldiers = [u for u in late_frame.units if u.owner == 0 and u.type_ref != "terran/scv"]
    assert len(port.of_kind("attack")[0].unit_refs) == len(soldiers)
