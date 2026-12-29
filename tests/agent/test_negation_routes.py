"""ADR-0038 regression: a refusal must never become an order (B1).

Two paths used to bypass the negation gate:

- the bare 造兵/出兵 fallback in ``IntentRouter.route`` (no keyword table involved);
- the LLM skill picker, which only sees a semantic skill id and never checked refusal words.

This file pins both, plus the clause-level ``is_negated`` that fixes "不用给我造医疗艇"
(the old 4-character prefix window missed negations longer than four characters).
"""

from __future__ import annotations

import json

import pytest

from agent import IntentRouter
from agent.intent_heuristics import NEGATIONS, is_negated
from agent.router import NoThinkLLMParser

NEGATED_TRAIN_PHRASES = (
    "别造兵",
    "不用出兵",
    "不要出兵",
    "别出兵",
    "不用给我造医疗艇",
    "别给我造医疗艇",
    "我完全不想造兵",
    "千万不要造兵",
    "别再出兵了",
)

POSITIVE_TRAIN_PHRASES = ("造兵", "出兵")


@pytest.mark.parametrize("message", NEGATED_TRAIN_PHRASES)
def test_negated_train_phrases_only_chat(message: str) -> None:
    result = IntentRouter().route(message)
    assert result["action"] == "chat", (message, result)
    assert "op_payload" not in result, (message, result)


@pytest.mark.parametrize("message", POSITIVE_TRAIN_PHRASES)
def test_positive_train_phrases_still_order(message: str) -> None:
    result = IntentRouter().route(message)
    assert result["action"] == "runtime_op", (message, result)
    assert result["op_payload"] == {"op": "macro_command", "command": "train_unit", "type_ref": ""}


@pytest.mark.parametrize("message", ("造兵是什么意思", "出兵啥意思", "造兵怎么理解"))
def test_questions_about_train_are_chat(message: str) -> None:
    result = IntentRouter().route(message)
    assert result["action"] == "chat", (message, result)
    assert "op_payload" not in result, (message, result)


@pytest.mark.parametrize("message", ("蹲着，别冲", "别出门", "别浪"))
def test_lexicalised_negatives_still_defend(message: str) -> None:
    """hold_ramp owns these phrases; the negation *is* the command."""
    result = IntentRouter().route(message)
    assert result["action"] == "flow_patch", (message, result)
    assert result["patch"]["strategy_ref"] == "hold_ramp"


def test_skill_path_negation_uses_the_clause_not_the_whole_line() -> None:
    # 不用补兵 used to be handled before this branch; keep it refused.
    assert IntentRouter().route("不用补兵")["action"] == "chat"
    # The skill layer's own keyword (医疗艇) is five characters after the negation:
    # the old 4-char prefix window missed it.
    assert IntentRouter().route("不用给我造医疗艇")["action"] == "chat"
    # A negation in a previous clause must not veto a plain order in this clause.
    assert IntentRouter().route("别担心，前压")["action"] == "flow_patch"


def test_is_negated_is_clause_scoped() -> None:
    assert is_negated("不用给我造医疗艇", "医疗艇")
    assert is_negated("别造兵", "造兵")
    assert not is_negated("别担心，前压", "前压")
    assert not is_negated("别冲", "别冲")  # lexicalised command
    assert not is_negated("造兵", "造兵")


def test_no_refusal_reaches_the_game_for_any_negation_word() -> None:
    """Meta guard: every negated phrasing in this file must stay out of live actions."""
    router = IntentRouter()
    for message in NEGATED_TRAIN_PHRASES:
        assert any(neg in message for neg in NEGATIONS), message
        action = router.route(message)["action"]
        assert action not in {"flow_patch", "runtime_op", "tactics_apply"}, (message, action)


class _FakeLLM:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    def complete(self, prompt: str) -> str:  # noqa: ARG002 - protocol shape
        return json.dumps(self.payload)


def test_llm_pick_with_negation_does_not_execute() -> None:
    """The LLM path used to be unguarded; a semantically-picked tactics skill must obey the refusal."""
    client = _FakeLLM({"intent": "skill", "skill": "tactics_apply"})
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=client))
    result = router.route("先别用那套")
    assert result["action"] == "chat", result


def test_llm_pick_without_negation_still_works() -> None:
    client = _FakeLLM({"intent": "skill", "skill": "tactics_apply"})
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=client))
    result = router.route("把刚才那套用上")
    assert result["action"] == "preview" and result["candidate"]["action"] == "tactics_apply", result
