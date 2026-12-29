"""OpenAI-compatible LLM client tests using httpx MockTransport."""

from __future__ import annotations

import httpx
import pytest

from agent import OpenAICompatibleLLMClient


def test_llm_client_complete_with_mock_transport() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer test-key"
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "ok"}}]},
        )

    client = OpenAICompatibleLLMClient(
        api_key="test-key",
        base_url="https://example.com/v1",
        transport=httpx.MockTransport(handler),
    )
    assert client.complete("hello") == "ok"


def test_llm_client_requires_key() -> None:
    client = OpenAICompatibleLLMClient(api_key="")
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        client.complete("hello")
