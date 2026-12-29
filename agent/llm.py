"""OpenAI-compatible LLM client for NoThinkLLMParser (M7).

The client reads standard environment variables and returns raw text from a
chat completion.  It intentionally does no tool calling and no reasoning loop.
"""

from __future__ import annotations

import os
from typing import Any

import httpx


def _default_model(base_url: str) -> str:
    """A DeepSeek endpoint with an OpenAI model name is a 404 that looks like a dead key.

    The setup page only asks for the base URL, so asking the player to also name the model
    is how "为什么它没反应" happened (006 P2-5).
    """
    return "deepseek-chat" if "deepseek" in base_url.lower() else "gpt-4o-mini"


class OpenAICompatibleLLMClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
        max_tokens: int | None = None,
        transport: Any = None,
    ):
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = base_url or os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1"
        self.model = model or os.environ.get("LLM_MODEL") or _default_model(self.base_url)
        self.timeout = timeout
        # 200 只够非推理模型。推理模型（deepseek-v4-pro 一类）先花掉几百个思考 token，
        # content 会是空串、finish_reason=length，调用方拿 '' 去 json.loads 直接抛异常，
        # 于是静默回退到关键词表——玩家永远不知道模型的话被掐断在半句。
        # 实测同一 prompt：max_tokens=200 时「把农民都拉去打架」reasoning_tokens=200、content=''；
        # 放到 800 才答出 {"intent":"skill","skill":"not_supported"}。
        # Live Flash planning turns exceeded 1,500 generated tokens. Respect
        # explicit budgets, including on OpenAI-compatible proxy endpoints.
        default_budget = "4000" if self.model.lower().startswith("deepseek") else "1500"
        self.max_tokens = (
            max_tokens if max_tokens is not None else int(os.environ.get("LLM_MAX_TOKENS", default_budget))
        )
        self._transport = transport

    def complete(self, prompt: str) -> str:
        return self._complete(prompt)

    def complete_directive(self, prompt: str, system: str) -> str:
        return self._complete(prompt, system)

    def complete_campaign(self, prompt: str) -> str:
        from planning.campaign import CLASSIFIER

        if prompt.startswith("SC2人族合成部队"):
            from planning.combined import CLASSIFIER as ARMS_CLASSIFIER

            return self._complete(prompt, ARMS_CLASSIFIER)
        return self._complete(prompt, CLASSIFIER)

    def _payload(self, prompt: str, system: str | None):
        if not self.api_key:
            raise ValueError("OPENAI_API_KEY is not configured")
        url = self.base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        messages = [{"role": "user", "content": prompt}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": self.max_tokens,
        }
        return url, headers, payload

    async def complete_directive_async(self, prompt: str, system: str) -> str:
        """Dedicated connection lifetime, so cancelling a preview cannot close gameplay I/O."""
        url, headers, payload = self._payload(prompt, system)
        async with httpx.AsyncClient(timeout=self.timeout, transport=self._transport) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]

    def _complete(self, prompt: str, system: str | None = None) -> str:
        url, headers, payload = self._payload(prompt, system)
        with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return data["choices"][0]["message"]["content"]
