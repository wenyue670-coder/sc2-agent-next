"""Agent router tests (ADR-0005 subset)."""

from __future__ import annotations

import pytest

from agent import IntentRouter, NoThinkLLMParser, OpenAICompatibleLLMClient, PatchValidator


class _FakeLLM:
    def __init__(self, output: str):
        self.output = output

    def complete(self, prompt: str) -> str:
        return self.output


def test_fast_rule_table_short_circuits() -> None:
    router = IntentRouter()
    assert router.route("look")["action"] == "look"
    assert router.route("start")["action"] == "start"


def test_llm_parser_strict_json() -> None:
    parser = NoThinkLLMParser()
    patch = parser.parse('{"op": "set_param", "instance_id": "m0", "path": "marine_target", "value": 12}')
    assert patch["op"] == "set_param"


def test_llm_parser_rejects_free_text() -> None:
    parser = NoThinkLLMParser()
    with pytest.raises(ValueError):
        parser.parse("please build more marines")


def test_llm_parser_normalizes_param_alias() -> None:
    parser = NoThinkLLMParser()
    patch = parser.parse('{"op": "set_param", "param": "min_marines", "value": 8}')
    assert patch == {"op": "set_param", "path": "min_marines", "value": 8, "instance_id": "main"}


def test_llm_parser_uses_client_for_natural_language() -> None:
    parser = NoThinkLLMParser(
        llm_client=_FakeLLM('{"op": "set_param", "instance_id": "m0", "path": "marine_target", "value": 16}')
    )
    patch = parser.parse_message("把枪兵目标改成 16")
    assert patch["op"] == "set_param"
    assert patch["value"] == 16


def test_patch_validator_requires_fields() -> None:
    validator = PatchValidator()
    errors = validator.validate({"op": "release_group"})
    assert any("group_id" in e for e in errors)
    assert validator.validate({"op": "release_group", "group_id": "G1"}) == []


def test_simple_chinese_set_param_without_llm() -> None:
    parser = NoThinkLLMParser()
    patch = parser.parse_message("把 min_marines 改成 8")
    assert patch == {"op": "set_param", "instance_id": "main", "path": "min_marines", "value": 8}


def test_quick_command_hold_phrases() -> None:
    router = IntentRouter()
    for phrase in ["蹲着，别冲", "别出门", "守着"]:
        result = router.route(phrase)
        assert result["action"] == "flow_patch", phrase
        assert result["patch"]["strategy_ref"] == "hold_ramp", phrase


def test_quick_command_chinese_slang() -> None:
    router = IntentRouter()
    assert router.route("一波")["patch"]["strategy_ref"] == "bio_push"
    assert router.route("猥琐")["patch"]["strategy_ref"] == "hold_ramp"
    assert router.route("开矿")["action"] == "runtime_op"


def test_quick_command_forward() -> None:
    router = IntentRouter()
    result = router.route("前压")
    assert result["action"] == "flow_patch"
    assert result["patch"]["strategy_ref"] == "bio_push"


def test_quick_command_expand() -> None:
    router = IntentRouter()
    result = router.route("开矿")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "expand"


def test_quick_command_train_specific_unit() -> None:
    router = IntentRouter()
    result = router.route("出航母")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "train_unit"
    assert result["op_payload"]["type_ref"] == "protoss/carrier"

    result2 = router.route("爆蟑螂")
    assert result2["op_payload"]["type_ref"] == "zerg/roach"

    result3 = router.route("造农民")
    assert result3["op_payload"]["type_ref"] == "terran/scv"

    result4 = router.route("造矿工")
    assert result4["op_payload"]["type_ref"] == "terran/scv"


def test_move_group_command() -> None:
    router = IntentRouter()
    for msg in ("移动", "让一个SCV移动", "往前走"):
        result = router.route(msg)
        assert result["action"] == "runtime_op", msg
        assert result["op_payload"]["command"] == "move_group", msg


def test_quick_command_build_air() -> None:
    router = IntentRouter()
    result = router.route("造空军")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "build_air"


def test_quick_command_research() -> None:
    router = IntentRouter()
    result = router.route("研究兴奋剂")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "research"


def test_quick_command_build_production() -> None:
    router = IntentRouter()
    result = router.route("造兵营")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "build_production"


def test_quick_command_apply_tactics() -> None:
    router = IntentRouter()
    result = router.route("应用战术")
    assert result["action"] == "tactics_apply"
    result2 = router.route("启用脚本")
    assert result2["action"] == "tactics_apply"


def test_quick_command_edit_tactics() -> None:
    router = IntentRouter()
    result = router.route("编辑战术：把 min_units 改成 8")
    assert result["action"] == "tactics_edit"
    assert "min_units" in result["description"]

    result2 = router.route("修改一下虫族战术：把 engage_radius 改成 10")
    assert result2["action"] == "tactics_edit"
    assert result2["race"] == "zerg"


def test_chat_uses_llm_when_available() -> None:
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_FakeLLM("先开二矿，再补兵营。人类朋友！")))
    result = router.route("我现在打天梯，前期怎么运营？")
    assert result["action"] == "chat"
    assert result["reply"] == "先开二矿，再补兵营。人类朋友！"


def test_simple_greeting_uses_fast_local_reply() -> None:
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_FakeLLM("不应被调用")))
    result = router.route("你好")
    assert result["action"] == "chat"
    assert "你好" in result["reply"]


def test_chat_off_topic_reply() -> None:
    router = IntentRouter()
    result = router.route("你好，随便聊聊")
    assert result["action"] == "chat"
    assert result["reply"]

    result2 = router.route("今天天气怎么样")
    assert result2["action"] == "chat"
    assert "天气" in result2["reply"]


def test_strategy_question_is_chat_not_flow_patch() -> None:
    router = IntentRouter()
    result = router.route("我现在打算打一个很难的地图，天梯难度，对此你有什么策略吗？")
    assert result["action"] == "chat"
    assert result["reply"]


def test_simple_tactics_request_gets_useful_fallback() -> None:
    router = IntentRouter()
    result = router.route("你可以给我一些简单的战术吗？")
    assert result["action"] == "chat"
    assert "前压" in result["reply"] or "守家" in result["reply"]


def test_how_to_proceed_gets_useful_fallback() -> None:
    router = IntentRouter()
    result = router.route("现在你打算继续怎么做呢？")
    assert result["action"] == "chat"
    assert "前压" in result["reply"] or "守家" in result["reply"] or "补" in result["reply"]


def test_how_to_proceed_uses_llm_when_available() -> None:
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_FakeLLM("我会先按当前策略继续运营。")))
    result = router.route("现在你打算继续怎么做呢？")
    assert result["action"] == "chat"
    assert result["reply"] == "我会先按当前策略继续运营。"


def test_situation_report_is_chat_not_look() -> None:
    router = IntentRouter()
    result = router.route("对面侦察兵来了，我们没有兵")
    assert result["action"] == "chat"
    assert result["reply"]


def test_scout_command_sends_a_real_scout() -> None:
    """侦察要真的派人出门。

    旧契约是 {"action": "look"}：执行层没有对应实现，玩家在真机上连着三局说"侦察"，
    一个农民都没动过，界面上还只显示一个字符串 look。现在它是一条 macro_command。
    """
    router = IntentRouter()
    result = router.route("那先探下路吧")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "scout"


def test_question_with_kankan_is_not_a_scout() -> None:
    """「看看现在多少人口」是提问，不是侦察指令。"""
    router = IntentRouter()
    result = router.route("看看我现在多少人口")
    assert result["action"] == "query_state"


def test_unit_alias_without_a_verb_is_not_a_training_order() -> None:
    """「把农民都拉去打架」里有"农民"，但那不是让你去训练工程车。"""
    router = IntentRouter()
    result = router.route("把农民都拉去打架")
    assert result["action"] != "runtime_op" or result.get("op_payload", {}).get("command") != "train_unit"


def test_count_is_parsed_from_the_order() -> None:
    """数量词是玩家最直觉的表达，不该被丢掉。"""
    router = IntentRouter()
    result = router.route("造三个机枪兵")
    assert result["op_payload"]["count"] == 3
    assert router.route("多造点农民")["op_payload"]["count"] == 3


def test_structure_alias_builds_that_structure() -> None:
    """「造一个工程站」以前只能掉进闲聊兜底。"""
    router = IntentRouter()
    result = router.route("造一个工程站")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["command"] == "build_structure"
    assert result["op_payload"]["type_ref"] == "terran/engineering_bay"


def test_strategy_question_with_command_word_stays_chat() -> None:
    router = IntentRouter()
    for msg in ("前压还是防守？", "你看看这个地图怎么样？"):
        result = router.route(msg)
        assert result["action"] == "chat", msg
        assert result["reply"]


def test_llm_can_select_skill_for_flexible_phrasing() -> None:
    """The phrase must contain NO local keyword, or this proves nothing.

    The previous version used 帮我占领二矿, and 二矿 is an expand keyword - the local table
    answered it and the LLM path was never entered. The selector was in fact dead code and
    this test gave it credit anyway.
    """
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_FakeLLM('{"intent": "skill", "skill": "expand"}')))
    phrase = "帮我把地盘铺开一点"
    assert router.skills.match(phrase, phrase) is None, "phrase must not match a local keyword"
    result = router.route(phrase)
    assert result["action"] == "preview"
    assert result["candidate"]["op_payload"]["command"] == "expand"


def test_llm_skill_missing_unit_asks_for_unit() -> None:
    """When the LLM picks train_unit but the message names no unit, ask - do not guess.

    Uses a phrase with no local keyword so the LLM path is genuinely exercised; 造兵 now
    resolves to the race default before ever reaching here.
    """
    router = IntentRouter(
        llm_parser=NoThinkLLMParser(llm_client=_FakeLLM('{"intent": "skill", "skill": "train_unit"}'))
    )
    phrase = "给我弄点能打的东西"
    assert router.skills.match(phrase, phrase) is None
    result = router.route(phrase)
    assert result["action"] == "chat"
    assert "什么单位" in result["reply"]


def test_bare_build_army_resolves_to_the_race_default() -> None:
    """造兵 names no unit, but the intent is unmistakable and the runtime knows the race.

    Observed in a real match: seven 造兵 in four minutes, seven identical "which unit?"
    replies, and 5290 minerals never spent.
    """
    router = IntentRouter()
    for phrase in ("造兵", "出兵"):
        result = router.route(phrase)
        assert result["action"] == "runtime_op", phrase
        payload = result["op_payload"]
        assert payload["command"] == "train_unit"
        assert payload["type_ref"] == "", "empty means 'the usual unit for this race'"


def test_bare_train_still_asks_because_it_could_mean_workers() -> None:
    router = IntentRouter()
    result = router.route("训练")
    assert result["action"] == "chat"
    assert "什么单位" in result["reply"]


def test_llm_can_reply_chat_for_advice() -> None:
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_FakeLLM("我觉得应该先防守。")))
    result = router.route("现在应该怎么办")
    assert result["action"] == "chat"
    assert result["reply"] == "我觉得应该先防守。"


def test_unrelated_topic_does_not_switch_strategy() -> None:
    router = IntentRouter(
        llm_parser=NoThinkLLMParser(
            llm_client=_FakeLLM(
                '{"op": "switch_strategy", "instance_id": "main", "strategy_ref": "bio_push", "params": {}}'
            )
        )
    )
    result = router.route("讲个故事")
    assert result["action"] == "chat"
    assert result["reply"]


def test_quick_command_generate_tactics() -> None:
    router = IntentRouter()
    result = router.route("生成战术：追猎者打带跑，遇到敌人先集火再后撤")
    assert result["action"] == "tactics_generate"
    assert result["race"] == "protoss"
    assert "追猎者" in result["description"]

    result2 = router.route("写一个虫族战术：小狗包夹")
    assert result2["action"] == "tactics_generate"
    assert result2["race"] == "zerg"


def test_quick_command_pause() -> None:
    router = IntentRouter()
    result = router.route("暂停")
    assert result["action"] == "runtime_op"
    assert result["op_payload"]["op"] == "pause_strategy"


def test_openai_client_requires_key() -> None:
    client = OpenAICompatibleLLMClient(api_key="")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        client.complete("hi")


def test_router_rejects_invalid_patch() -> None:
    router = IntentRouter()
    result = router.route('{"op": "release_group"}')
    assert result["action"] == "rejected"
    assert result["errors"]
