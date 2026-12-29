"""API smoke tests."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from api import LiveProviders, create_app
from game import Point2

# The CSRF guard (006 P0-4) only trusts loopback hosts; TestClient's default host is
# "testserver", so address the app the way the cockpit does.
BASE_URL = "http://127.0.0.1:8000"


def _client(**providers: Any) -> TestClient:
    return TestClient(create_app(LiveProviders(**providers)), base_url=BASE_URL)


def test_health() -> None:
    client = _client()
    assert client.get("/api/health").json() == {"status": "ok"}


def test_state_fake_payload() -> None:
    client = _client()
    data = client.get("/api/state").json()
    assert "players" in data
    assert "units" in data


def test_command_route() -> None:
    client = _client()
    res = client.post("/api/command", json={"message": "look"})
    assert res.status_code == 200
    assert res.json()["action"] == "look"


def test_direct_command_route() -> None:
    calls = []

    def handler(unit_refs: list[str], action: str, target: Point2) -> dict:
        calls.append((unit_refs, action, (target.x, target.y)))
        return {"ok": True}

    client = _client(direct_command_handler=handler)
    res = client.post(
        "/api/command/direct",
        json={"unit_refs": ["u1"], "action": "move", "target": {"x": 1.0, "y": 2.0}},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert calls == [(["u1"], "move", (1.0, 2.0))]


def test_history_endpoint() -> None:
    client = _client()
    data = client.get("/api/history").json()
    assert "minerals" in data
    assert "supply_used" in data


def test_history_provider_injected() -> None:
    client = _client(
        live_history_provider=lambda: {"minerals": [(0.0, 1)], "vespene": [], "supply_used": [], "supply_cap": []}
    )
    data = client.get("/api/history").json()
    assert data["minerals"] == [[0.0, 1]]


def test_game_status_includes_session() -> None:
    client = _client()
    data = client.get("/api/game/status").json()
    assert "session" in data


def test_projection_provider_injected() -> None:
    client = _client(
        live_projection_provider=lambda: {"minerals": [(0.0, 1)], "supply_used": [], "vespene": [], "supply_cap": []}
    )
    data = client.get("/api/projection").json()
    assert data["minerals"] == [[0.0, 1]]


def test_hud_served() -> None:
    client = _client()
    res = client.get("/hud")
    assert res.status_code == 200
    assert "SC2 HUD" in res.text
    assert "hud-close" in res.text
    assert 'type="module"' in res.text


def test_ui_js_no_native_confirm() -> None:
    client = _client()
    for path in ("/static/app.js", "/static/hud.js"):
        res = client.get(path)
        assert res.status_code == 200
        assert "confirm(" not in res.text
    hud_js = client.get("/static/hud.js").text
    assert "close_window" in hud_js
    assert "createVoiceController" in hud_js
    voice_js = client.get("/static/voice.js").text
    assert "recognition.stop()" in voice_js
    assert "createVoiceController" in voice_js


def test_index_served() -> None:
    client = _client()
    res = client.get("/")
    assert res.status_code == 200
    assert "SC2 Agent Next" in res.text
    assert "退出" in res.text
    assert "/setup" in res.text
    assert "chat-selfcheck" in res.text


def test_setup_page_served() -> None:
    client = _client()
    res = client.get("/setup")
    assert res.status_code == 200
    assert "API Key" in res.text
    assert "Base URL" in res.text
    assert "Model" in res.text
    assert "保存并进入驾驶舱" in res.text
    assert "next-steps" in res.text


def test_setup_config_route(monkeypatch, work_dir) -> None:
    monkeypatch.setattr("core.user_config.CONFIG_PATH", work_dir / "config.json")
    # The secret goes to the credentials file now; without this the test would write to the
    # real per-user profile.
    monkeypatch.setattr("core.user_config.CREDENTIALS_PATH", work_dir / "credentials.json")
    client = _client()
    payload = {
        "sc2_path": "",
        "race": "zerg",
        "strategy_ref": "worker_rush",
        "group_type_ref": "zerg/drone",
        "macro_enabled": True,
        "macro_interval": 2.0,
        "game_seconds": 120,
        "overlay": False,
        "api_key": "sk-test-1234567890",
        "openai_base_url": "https://example.com/v1",
        "llm_model": "test-model",
    }
    res = client.post("/api/setup/config", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    # The echo is masked; the raw secret never comes back over HTTP.
    assert data["saved"]["api_key"] == "sk-tes...7890"
    assert data["saved"]["has_api_key"] is True
    assert data["saved"]["openai_base_url"] == "https://example.com/v1"
    assert data["saved"]["llm_model"] == "test-model"

    # Saving again with an empty api_key keeps the stored one instead of wiping it.
    from core.user_config import load_config

    again = client.post("/api/setup/config", json={**payload, "api_key": ""})
    assert again.json()["saved"]["has_api_key"] is True
    assert load_config().api_key == "sk-test-1234567890"


def test_command_chat_off_topic() -> None:
    client = _client()
    res = client.post("/api/command", json={"message": "你好，随便聊聊"})
    assert res.status_code == 200
    data = res.json()
    assert data["action"] == "chat"
    assert "reply" in data


def test_command_route_generates_tactics() -> None:
    client = _client()
    res = client.post("/api/command", json={"message": "生成战术：追猎者打带跑"})
    assert res.status_code == 200
    data = res.json()
    assert data["action"] == "tactics_generate"
    assert data["strategy"]["race"] == ["protoss"]


def test_command_route_applies_last_tactics() -> None:
    calls = []

    def handler(strategy: dict, instance_id: str, group_id: str) -> dict:
        calls.append((strategy["id"], instance_id, group_id))
        return {"ok": True, "strategy_ref": strategy["id"]}

    client = _client(tactics_apply_handler=handler, tactics_list_handler=lambda: [])
    client.post("/api/tactics/generate", json={"description": "追猎拉扯", "race": "protoss"})
    res = client.post("/api/command", json={"message": "应用战术"})
    assert res.status_code == 200
    data = res.json()
    assert data["action"] == "tactics_apply"
    assert data["apply"]["ok"] is True
    assert calls


def test_command_route_edits_last_tactics() -> None:
    client = _client()
    client.post("/api/tactics/generate", json={"description": "追猎拉扯", "race": "protoss"})
    res = client.post("/api/command", json={"message": "编辑战术：把 min_units 改成 8"})
    assert res.status_code == 200
    data = res.json()
    assert data["action"] == "tactics_edit"
    assert data["strategy"]["params"]["min_units"]["default"] == 8


def test_tactics_edit_route() -> None:
    client = _client()
    gen = client.post("/api/tactics/generate", json={"description": "追猎拉扯", "race": "protoss"}).json()["strategy"]
    res = client.post(
        "/api/tactics/edit",
        json={"description": "把 min_units 改成 8", "strategy": gen, "race": "protoss"},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["strategy"]["params"]["min_units"]["default"] == 8


def test_maps_route() -> None:
    client = _client()
    res = client.get("/api/maps")
    assert res.status_code == 200
    assert "maps" in res.json()


def test_plan_audit_route() -> None:
    client = _client()
    res = client.get("/api/plan/audit")
    assert res.status_code == 200
    assert "audit_log" in res.json()


def test_plan_context_route() -> None:
    client = _client()
    res = client.get("/api/plan/context")
    assert res.status_code == 200
    data = res.json()
    assert "map" in data
    assert "state" in data
    assert "maps" in data
    assert "map_geometry" in data


def test_plan_advise_route() -> None:
    client = _client()
    res = client.post("/api/plan/advise", json={"message": "先防守", "focus": "auto"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert "proposal" in data
    assert data["proposal"]["rationale_zh"]


def test_plan_rollback_route() -> None:
    client = _client()
    client.post("/api/plan/apply", json={"message": "", "focus": "auto"})
    res = client.post("/api/plan/rollback", json={})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is False
    assert "rolled_back" not in data


def test_plan_apply_route() -> None:
    client = _client()
    res = client.post("/api/plan/apply", json={"message": "", "focus": "auto"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is False
    assert "applied" not in data


def test_tactics_generate_route() -> None:
    client = _client()
    res = client.post("/api/tactics/generate", json={"description": "追猎打带跑", "race": "protoss"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["strategy"]["race"] == ["protoss"]


def test_tactics_apply_route() -> None:
    calls = []

    def handler(strategy: dict, instance_id: str, group_id: str) -> dict:
        calls.append((strategy["id"], instance_id, group_id))
        return {"ok": True, "strategy_ref": strategy["id"]}

    client = _client(tactics_apply_handler=handler, tactics_list_handler=lambda: [])
    res = client.post(
        "/api/tactics/apply",
        json={
            "strategy": {"id": "custom_test", "initial_step": "s", "steps": []},
            "instance_id": "custom",
            "group_id": "main_group",
        },
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert calls == [("custom_test", "custom", "main_group")]


def test_tactics_list_route() -> None:
    client = _client(tactics_list_handler=lambda: [{"id": "custom_test"}])
    data = client.get("/api/tactics/list").json()
    assert data["strategies"] == [{"id": "custom_test"}]


def test_shutdown_route_requires_confirmation() -> None:
    calls = []

    def handler() -> None:
        calls.append(True)

    client = _client(shutdown_handler=handler)

    unconfirmed = client.post("/api/shutdown", json={})
    assert unconfirmed.status_code == 200
    assert unconfirmed.json()["ok"] is False
    assert calls == [], "an unconfirmed request must not kill a running game"

    res = client.post("/api/shutdown", json={"confirm": True})
    assert res.status_code == 200
    assert res.json()["ok"] is True
    assert calls == [True]


def test_production_audit_log_is_bounded_and_ids_never_repeat() -> None:
    """回滚账本不能无界增长；裁剪后 id 也不能回头重用，否则回滚会撞上旧条目。"""
    from api.audit import LIMIT, audit_log, next_audit_id, record_audit

    audit_log.clear()
    try:
        ids = [next_audit_id() for _ in range(LIMIT + 25)]
        for audit_id in ids:
            record_audit({"audit_id": audit_id})
        assert len(audit_log) == LIMIT
        kept = [entry["audit_id"] for entry in audit_log]
        assert kept == ids[-LIMIT:], "账本必须保留最新的那一段"
        assert len(set(kept)) == len(kept), "裁剪后 id 不能重复"
    finally:
        audit_log.clear()
