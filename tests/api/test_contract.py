"""API contract tests: verify stable endpoint shapes for the frontend."""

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


client = _client()


def test_health_contract() -> None:
    data = client.get("/api/health").json()
    assert data == {"status": "ok"}


def test_state_contract() -> None:
    data = client.get("/api/state").json()
    for key in ("running", "seq", "game_time", "tick", "players", "units", "buildings", "map_layers"):
        assert key in data, f"missing /api/state.{key}"


def test_live_merges_the_polled_surfaces() -> None:
    """Q5: the cockpit's 1s poll is one request, but the payload keeps the old shapes."""
    data = client.get("/api/live").json()
    assert {"state", "flow", "projection", "history", "macro", "health"} <= set(data)
    assert data["state"]["source"] == "fake"
    assert "strategies" in data["flow"]
    assert "warnings" in data["projection"]


def test_live_uses_injected_providers_once() -> None:
    error = {"reason": "boom"}
    live_client = _client(
        live_state_provider=lambda: {"seq": 7, "running": True},
        live_flow_provider=lambda: {"strategies": [{"instance_id": "x"}], "groups": []},
        apply_errors_provider=lambda: [error],
    )
    data = live_client.get("/api/live").json()
    assert data["state"]["seq"] == 7
    assert data["flow"]["strategies"][0]["instance_id"] == "x"
    assert data["health"]["apply_errors"] == [error]


def test_synthetic_state_is_labelled_as_such() -> None:
    """The cockpit refuses to present fake numbers as real, so the marker is a contract.

    Without a live provider /api/state answers with a synthetic snapshot; browser/static/format.js
    keys the "演示数据" notice off exactly this field (005 U2).
    """
    data = client.get("/api/state").json()
    assert data["source"] == "fake"
    assert data["running"] is False


def test_health_surfaces_refused_commands() -> None:
    """A command SC2 refused must be reachable by the UI, not only by reading the log (005 U1)."""
    error = {
        "intent_id": "i1",
        "kind": "attack",
        "unit_refs": ["u1"],
        "reason": "no own unit matched",
        "game_time": 9.5,
    }
    with_errors = _client(apply_errors_provider=lambda: [error])
    data = with_errors.get("/api/health").json()
    assert data["apply_errors"] == [error]
    assert data["apply_error_count"] == 1
    assert "apply_errors" not in client.get("/api/health").json()


def test_flow_contract() -> None:
    data = client.get("/api/flow").json()
    assert "strategies" in data
    assert "groups" in data


def test_history_contract() -> None:
    history_client = _client(
        live_history_provider=lambda: {"minerals": [], "vespene": [], "supply_used": [], "supply_cap": []}
    )
    data = history_client.get("/api/history").json()
    for key in ("minerals", "vespene", "supply_used", "supply_cap"):
        assert key in data


def test_projection_contract() -> None:
    projection_client = _client(
        live_projection_provider=lambda: {"minerals": [], "vespene": [], "supply_used": [], "supply_cap": []}
    )
    data = projection_client.get("/api/projection").json()
    for key in ("minerals", "vespene", "supply_used", "supply_cap"):
        assert key in data


def test_projection_carries_its_warnings() -> None:
    """A curve without its warnings hides the parts the model knows are wrong (005 U12)."""
    assert "warnings" in client.get("/api/projection").json()


def test_catalog_names_contract() -> None:
    """The cockpit needs Chinese names, otherwise it shows raw type_refs (005 U7)."""
    data = client.get("/api/catalog/names").json()
    assert data["names"]["terran/marine"]
    assert data["names"]["zerg/zergling"]


def test_command_contract() -> None:
    data = client.post("/api/command", json={"message": "前压"}).json()
    assert "action" in data


def test_setup_status_contract() -> None:
    data = client.get("/api/setup/status").json()
    assert "saved" in data
    assert "env" in data
    assert "llm_configured" in data
    assert "saved_llm_configured" in data
    assert "llm_requires_restart" in data
    for key in ("api_key_masked", "has_api_key", "openai_base_url", "llm_model"):
        assert key in data["saved"]
    # The stored secret itself must never cross the HTTP boundary.
    assert "api_key" not in data["saved"]


def test_overlay_contract() -> None:
    data = client.post("/api/overlay/open", json={"port": 8000, "click_through": False}).json()
    assert "ok" in data


def test_voice_contract() -> None:
    data = client.post("/api/voice", json={"message": "前压"}).json()
    assert "action" in data
    assert "text" in data


def test_voice_and_command_share_same_router() -> None:
    msg = "现在你打算继续怎么做呢？"
    cmd = client.post("/api/command", json={"message": msg}).json()
    voice = client.post("/api/voice", json={"message": msg}).json()
    assert cmd["action"] == voice["action"]
    assert cmd.get("reply") == voice.get("reply")


def test_asr_contract() -> None:
    data = client.post(
        "/api/asr/transcribe",
        json={"audio_base64": "", "filename": "audio.webm"},
    ).json()
    assert "ok" in data


def test_macro_contract() -> None:
    data = client.get("/api/macro").json()
    assert "enabled" in data
    res = client.post("/api/macro", json={"enabled": False})
    assert res.status_code == 200


def test_plan_context_contract() -> None:
    data = client.get("/api/plan/context").json()
    assert "map" in data
    assert "state" in data
    assert "regions" in data["map"]
    assert "maps" in data
    assert "map_geometry" in data


def test_maps_contract() -> None:
    data = client.get("/api/maps").json()
    assert "maps" in data


def test_plan_advise_contract() -> None:
    data = client.post("/api/plan/advise", json={"message": "前压", "focus": "auto"}).json()
    assert data["ok"] is True
    assert "proposal" in data
    assert "map_actions" in data["proposal"]
    assert "production_actions" in data["proposal"]


def test_tactics_generate_contract() -> None:
    data = client.post("/api/tactics/generate", json={"description": "小狗拉扯", "race": "zerg"}).json()
    assert data["ok"] is True
    assert "strategy" in data
    assert data["strategy"]["race"] == ["zerg"]


def test_tactics_apply_contract() -> None:
    def handler(strategy: dict, instance_id: str, group_id: str) -> dict:
        return {"ok": True, "strategy_ref": strategy["id"]}

    tactics_client = _client(tactics_apply_handler=handler, tactics_list_handler=lambda: [])
    data = tactics_client.post(
        "/api/tactics/apply",
        json={
            "strategy": {"id": "custom_test", "initial_step": "s", "steps": []},
            "instance_id": "custom",
            "group_id": "main_group",
        },
    ).json()
    assert data["ok"] is True


def test_tactics_list_contract() -> None:
    list_client = _client(tactics_list_handler=lambda: [{"id": "custom_test"}])
    data = list_client.get("/api/tactics/list").json()
    assert data["strategies"] == [{"id": "custom_test"}]


def test_shutdown_contract() -> None:
    def handler() -> None:
        pass

    shutdown_client = _client(shutdown_handler=handler)
    assert shutdown_client.post("/api/shutdown", json={}).json()["ok"] is False
    data = shutdown_client.post("/api/shutdown", json={"confirm": True}).json()
    assert data == {"ok": True}


def test_direct_command_contract() -> None:
    def handler(unit_refs: list[str], action: str, target: Point2) -> dict:
        return {"ok": True, "units": len(unit_refs), "action": action}

    direct_client = _client(direct_command_handler=handler)
    data = direct_client.post(
        "/api/command/direct",
        json={"unit_refs": ["u1"], "action": "move", "target": {"x": 1.0, "y": 2.0}},
    ).json()
    assert data["ok"] is True
