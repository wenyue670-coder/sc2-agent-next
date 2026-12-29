"""Verify the local model adapter without starting a game, server or network connection."""

import json

import pytest

from tools.llama_match import LocalClassifier, situation

PROMPT = "SC2人族合成部队。近75秒见过marine、siege_tank，HEAVY峰值4距今9秒。我方枪兵11掠夺2坦克1医疗机3，上次损失2%。"


def test_observation_preserves_contact_age_and_force():
    info = situation(PROMPT)
    assert "11 marines, 2 marauders, 1 tanks, 3 medivacs" in info
    assert "marine, siege_tank" in info
    assert "HEAVY count=4, age=9s" in info
    assert "unknown" in situation(PROMPT.replace("marine、siege_tank", "未见"))
    with pytest.raises(ValueError):
        situation("No roster")


def test_transcripts_separate_inference_from_receipts(tmp_path):
    exe, model = tmp_path / "server", tmp_path / "local.gguf"
    exe.write_bytes(b"dummy")
    model.write_bytes(b"local")

    def ask(text):
        return dict(input=situation(text), output="M L", parts=[dict(output="M"), dict(output="L")])

    client = LocalClassifier(tmp_path, exe, model, ask)
    assert client.complete(PROMPT) == "M L"
    assert client.complete(PROMPT) == "M L"
    (tmp_path / "match.jsonl").write_text(json.dumps(dict(kind="response", n=1, content="M L")), encoding="utf8")
    client.receipts()
    meta = json.loads((tmp_path / "model.json").read_text(encoding="utf8"))
    assert meta["model"] == "local" and len(meta["weights_sha256"]) == 64
    assert [r["recorded_in_game"] for r in meta["attempts"]] == [True, False]
    assert (tmp_path / "request-1.txt").read_text(encoding="utf8") == PROMPT
    assert (tmp_path / "answer-2.txt").read_text(encoding="utf8") == "M L"
    assert not list(tmp_path.glob("*.pending"))
