"""Optional cloud ASR client (OpenAI-compatible Whisper)."""

from __future__ import annotations

import os
from typing import Any, Protocol

import httpx


class ASRClient(Protocol):
    def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm") -> str: ...


class NoopASR:
    """Fallback when no cloud ASR is configured."""

    def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm") -> str:
        raise ValueError("Cloud ASR is not configured")


class OpenAIWhisperASR:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str = "whisper-1",
        timeout: float = 60.0,
    ):
        self.api_key = api_key or os.environ.get("ASR_API_KEY") or os.environ.get("OPENAI_API_KEY", "")
        self.base_url = (
            base_url
            or os.environ.get("ASR_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.openai.com/v1"
        )
        self.model = model or os.environ.get("ASR_MODEL", "whisper-1")
        self.timeout = timeout

    def transcribe(self, audio_bytes: bytes, filename: str = "audio.webm") -> str:
        if not self.api_key:
            raise ValueError("ASR_API_KEY / OPENAI_API_KEY is not configured")
        url = self.base_url.rstrip("/") + "/audio/transcriptions"
        files: dict[str, Any] = {"file": (filename, audio_bytes, "audio/webm")}
        data = {"model": self.model}
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                files=files,
                data=data,
            )
            resp.raise_for_status()
            result = resp.json()
        text = result.get("text", "").strip()
        if not text:
            raise ValueError("ASR returned empty text")
        return text


def create_asr_client() -> ASRClient:
    if os.environ.get("ASR_PROVIDER", "").lower() in {"openai", "whisper"}:
        return OpenAIWhisperASR()
    return NoopASR()
