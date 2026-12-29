"""Command understanding must not act on what the player forbade (ADR-0038).

The skill layer matches Chinese keywords by plain substring, which cannot tell
"前压" (do it) from "别前压" (don't) or "前压是什么意思" (what is it). Before this
guard, all three attached the bio_push strategy and pushed - the agent did the exact
thing the player had just ruled out, in a live game, with no way to notice.

The table below is the contract. Add a row before changing routing behaviour.
"""

from __future__ import annotations

import pytest

from agent import IntentRouter

# (message, expected action) - one row per phrasing we promise to get right.
CASES: tuple[tuple[str, str], ...] = (
    # --- negation must never execute the thing being refused ---
    ("别前压", "chat"),
    ("不要开矿", "chat"),
    ("不用补兵", "chat"),
    ("先不研究", "chat"),
    ("暂时不开矿", "chat"),
    ("我不想前压", "chat"),
    ("别造空军", "chat"),
    ("不许撤退", "chat"),
    # --- asking what/when is not ordering ---
    ("前压是什么意思", "chat"),
    ("开矿什么意思", "chat"),
    ("什么时候该开矿", "chat"),
    ("我想研究一下开矿的时机", "chat"),
    ("为什么要守家", "chat"),
    ("要不要前压", "chat"),
    ("该不该开矿", "chat"),
    ("能不能教我怎么守家", "chat"),
    ("讲讲侦查", "chat"),
    # --- asking for a script generates a script, it does not issue commands ---
    ("生成一个虫族快速扩张的战术", "tactics_generate"),
    ("写一个神族打带跑的脚本", "tactics_generate"),
    ("做一套人族守家的打法", "tactics_generate"),
    ("写一个虫族战术：小狗包夹", "tactics_generate"),
    # --- plain orders must still work exactly as before ---
    ("前压", "flow_patch"),
    ("一波", "flow_patch"),
    ("守家", "flow_patch"),
    ("猥琐", "flow_patch"),
    ("开矿", "runtime_op"),
    ("造农民", "runtime_op"),
    ("出航母", "runtime_op"),
    ("造兵营", "runtime_op"),
    ("研究兴奋剂", "runtime_op"),
    ("补兵", "runtime_op"),
    ("暂停", "runtime_op"),
    ("应用战术", "tactics_apply"),
    # 侦察从"只回一个 look 字符串"改成真的派农民出门，动作类型随之变成 runtime_op。
    ("那先探下路吧", "runtime_op"),
    # --- lexicalised negatives belong to hold_ramp and must keep working ---
    ("蹲着，别冲", "flow_patch"),
    ("别出门", "flow_patch"),
    ("别浪", "flow_patch"),
)


@pytest.mark.parametrize(("message", "expected"), CASES)
def test_router_action_contract(message: str, expected: str) -> None:
    router = IntentRouter()
    assert router.route(message)["action"] == expected, message


def test_no_negated_message_ever_reaches_the_game() -> None:
    """The red line: a refusal may become chat, never an order.

    flow_patch and runtime_op are the two actions that change the running game, so
    they are exactly what a negated message must never produce.
    """
    router = IntentRouter()
    for message, _ in CASES:
        if not any(neg in message for neg in ("别", "不要", "不用", "不想", "不许", "先不", "暂时不")):
            continue
        if message in ("蹲着，别冲", "别出门", "别浪"):
            continue  # hold_ramp owns these phrases; the negation *is* the order
        action = router.route(message)["action"]
        assert action not in {"flow_patch", "runtime_op"}, f"{message} -> {action}"


def test_hold_ramp_negatives_still_defend() -> None:
    router = IntentRouter()
    for message in ("蹲着，别冲", "别出门", "别浪"):
        result = router.route(message)
        assert result["patch"]["strategy_ref"] == "hold_ramp", message


def test_question_answer_comes_from_the_skill_catalog() -> None:
    """Answering "what is 前压" from the catalog works with no LLM configured."""
    router = IntentRouter()
    reply = router.route("前压是什么意思")["reply"]
    assert "前压" in reply
    assert "两船兵前压" in reply, "回答应当来自技能自己的描述，而不是通用兜底话术"


def test_declining_names_the_skill_it_did_not_run() -> None:
    router = IntentRouter()
    reply = router.route("不要开矿")["reply"]
    assert "开矿" in reply, "拒绝执行时必须说清拒绝的是哪一条，否则玩家无法确认它听懂了"


def test_generated_tactic_keeps_the_description_and_race() -> None:
    router = IntentRouter()
    result = router.route("生成一个虫族快速扩张的战术")
    assert result["race"] == "zerg"
    assert "扩张" in result["description"]


def test_build_barracks_wins_over_marine_alias() -> None:
    """造兵营 contains the alias 枪兵, so ordering decides what the player gets.

    The live match asked for a second barracks and received nothing usable: train_unit's
    keywords are every unit alias, and the alias matched first. That is exactly the kind
    of bug only a real game reveals.
    """
    router = IntentRouter()
    result = router.route("造兵营")
    assert result["action"] == "runtime_op", result
    assert result["op_payload"]["command"] == "build_production", result["op_payload"]


def test_marine_alias_still_trains_when_the_player_asks_for_marines() -> None:
    router = IntentRouter()
    result = router.route("训练枪兵")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "train_unit"
    assert result["op_payload"]["type_ref"] == "terran/marine"
