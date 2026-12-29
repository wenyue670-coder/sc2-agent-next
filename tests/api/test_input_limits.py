"""请求体上限与校验方式（12 项里的 #6 / #7）。

本机 API 也不该接受无上限的请求体：一次超大 payload 在任何 handler 跑之前就已经被解码进
内存。另外校验不能靠 assert——python -O 会把断言剥掉。
"""

from __future__ import annotations

import pathlib

from fastapi.testclient import TestClient

from api import app
from api.app import MAX_AUDIO_BASE64, MAX_TEXT, MAX_UNIT_REFS

CLIENT = TestClient(app, base_url="http://127.0.0.1:8000")


def test_oversized_audio_is_rejected() -> None:
    res = CLIENT.post("/api/asr/transcribe", json={"audio_base64": "A" * (MAX_AUDIO_BASE64 + 1)})
    assert res.status_code == 422, res.status_code


def test_oversized_voice_audio_is_rejected() -> None:
    res = CLIENT.post("/api/voice", json={"audio_base64": "A" * (MAX_AUDIO_BASE64 + 1)})
    assert res.status_code == 422, res.status_code


def test_too_many_unit_refs_are_rejected() -> None:
    res = CLIENT.post(
        "/api/command/direct",
        json={"unit_refs": ["u"] * (MAX_UNIT_REFS + 1), "action": "move", "target": {"x": 1.0, "y": 2.0}},
    )
    assert res.status_code == 422, res.status_code


def test_oversized_chat_message_is_rejected() -> None:
    res = CLIENT.post("/api/command", json={"message": "x" * (MAX_TEXT + 1)})
    assert res.status_code == 422, res.status_code


def test_normal_requests_still_pass() -> None:
    assert CLIENT.post("/api/command", json={"message": "look"}).status_code == 200
    assert CLIENT.post("/api/voice", json={"message": "前压"}).status_code == 200


def test_request_validation_does_not_rely_on_asserts() -> None:
    """python -O 会剥掉 assert：请求校验必须显式 raise。"""
    source = pathlib.Path(__file__).resolve().parents[2] / "api" / "schemas.py"
    assert "assert " not in source.read_text(encoding="utf-8")
