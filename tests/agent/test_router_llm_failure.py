"""A failing LLM must degrade *and say so* (red line: "降级运行并告警").

Discovered while verifying M7 with a real API key: one transient API error made the
cockpit answer with the canned local reply, which is indistinguishable from "the bot
has nothing useful to say". The fallback itself is correct; the silence was not.
"""

from __future__ import annotations

import logging

from agent import IntentRouter, NoThinkLLMParser


class _ExplodingLLM:
    """Stands in for an API that is down, rate-limited, or misconfigured."""

    def complete(self, prompt: str) -> str:
        raise RuntimeError("upstream 503")


def test_chat_falls_back_locally_and_logs_the_failure(caplog) -> None:  # type: ignore[no-untyped-def]
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_ExplodingLLM()))
    with caplog.at_level(logging.WARNING, logger="agent.router"):
        reply = router._llm_chat_reply("现在局势怎么样")
    assert reply, "降级后仍必须给玩家一句可用的回复"
    assert any("LLM chat reply failed" in record.message for record in caplog.records), (
        "LLM 调用失败必须留下 warning，否则偶发故障与'没话说'无法区分"
    )


def test_skill_selection_failure_is_logged_not_swallowed(caplog) -> None:  # type: ignore[no-untyped-def]
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_ExplodingLLM()))
    with caplog.at_level(logging.WARNING, logger="agent.router"):
        assert router._llm_select_skill("随便说点什么", "随便说点什么") is None
    assert any("LLM skill selection failed" in record.message for record in caplog.records)


def test_route_still_answers_when_the_llm_is_down() -> None:
    """The whole point of the fallback: a dead LLM must not break the chat box."""
    router = IntentRouter(llm_parser=NoThinkLLMParser(llm_client=_ExplodingLLM()))
    result = router.route("今天过得怎么样")
    assert result["action"] == "chat"
    assert result["reply"]
