"""LLM 客户端的默认值（006 P2-5）：只填 DeepSeek 的 base_url 时，模型名要跟着走。

此前默认模型写死 gpt-4o-mini：设置页只问 base URL，玩家填了 DeepSeek 却没填模型名，
请求打到 DeepSeek 拿 404，然后静默降级成关键词匹配——看起来就是"它没反应"。
"""

from __future__ import annotations

import pytest

from agent.llm import OpenAICompatibleLLMClient


@pytest.fixture(autouse=True)
def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_MODEL", "OPENAI_BASE_URL", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_default_model_follows_a_deepseek_base_url() -> None:
    client = OpenAICompatibleLLMClient(api_key="sk-test", base_url="https://api.deepseek.com")
    assert client.model == "deepseek-chat"


def test_default_model_stays_openai_without_a_deepseek_url() -> None:
    client = OpenAICompatibleLLMClient(api_key="sk-test")
    assert client.model == "gpt-4o-mini"


def test_explicit_model_always_wins() -> None:
    client = OpenAICompatibleLLMClient(api_key="sk-test", base_url="https://api.deepseek.com", model="deepseek-v4-pro")
    assert client.model == "deepseek-v4-pro"


def test_reasoning_budget_is_provider_specific_and_overridable(monkeypatch):
    monkeypatch.delenv("LLM_MAX_TOKENS", raising=False)
    assert OpenAICompatibleLLMClient(model="deepseek-flash").max_tokens == 4000
    assert OpenAICompatibleLLMClient(model="gpt-4o-mini").max_tokens == 1500
    monkeypatch.setenv("LLM_MAX_TOKENS", "800")
    assert OpenAICompatibleLLMClient(model="deepseek-v4-pro").max_tokens == 800
    assert OpenAICompatibleLLMClient(model="deepseek-flash", max_tokens=200).max_tokens == 200
