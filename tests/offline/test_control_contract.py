"""Exercise the HTTP endpoint, real pipeline, real frames and recorded final intents."""

from __future__ import annotations

from importlib import import_module

import pytest
from fastapi.testclient import TestClient

from api import LiveProviders, create_app
from tests.core.test_sustain_cycle import pipeline
from tests.support.repair_fixtures import raw
from tests.support.snapshots import real_frames


def cockpit(strategy="sustain_push", frame=-1):
    p, port = pipeline(strategy, macro=False, adaptive=True)
    p.on_raw_state(raw(real_frames()[frame]))
    port.clear()
    app = create_app(
        LiveProviders(live_state_provider=p.state_provider, flow_editor=p, runtime_command_handler=p.runtime_handler)
    )
    c = TestClient(app, base_url="http://127.0.0.1:8000")
    c.headers["X-SC2-Session"] = c.get("/api/state").json().get("session_id", "")
    return c, p, port


@pytest.mark.parametrize("phrase", ["停止进攻", "取消进攻", "暂停进攻", "别进攻"])
@pytest.mark.parametrize("strategy", ["sustain_push", None])
def test_stop_does_not_order_attack(phrase, strategy):
    c, p, port = cockpit(strategy)
    reply = c.post("/api/command", json={"message": phrase}).json()
    assert not port.submitted
    assert not p._macro_queue.total()
    if strategy:
        assert p.executor.strategies["main"].status == "PAUSED"
        assert "已暂停" in reply["reply"]
    else:
        assert not p.executor.strategies
        assert "没有" in reply["reply"]


@pytest.mark.parametrize(
    "phrase",
    [
        "我应该撤退吗",
        "还能再造几个枪兵？",
        "等我通知再进攻",
        "别撤退",
        "先别打了，把残血的拉回来，顺便多补点枪兵，等我通知再进攻。",
        "如果敌人来了就前压",
        "他说要撤退",
        "不要暂停进攻",
        "前压还是防守？",
        "取消训练枪兵",
        "别让他们撤退",
        "为什么要补人口",
        '{"op":"detach_strategy","instance_id":"main"}',
    ],
)
def test_readonly_or_ambiguous_cannot_mutate(phrase):
    c, p, port = cockpit()
    saved = p.editor.assembly.model_dump_json()
    for endpoint in ("command", "voice"):
        c.post("/api/" + endpoint, json={"message": phrase}).raise_for_status()
        assert p.editor.assembly.model_dump_json() == saved
        assert p.executor.strategies["main"].status == "RUNNING"
        assert not port.submitted and p._macro_queue.total() == 0


def test_explicit_order_preserves_quantity():
    c, p, port = cockpit()
    response = c.post("/api/command", json={"message": "造十个枪兵"})
    response.raise_for_status()
    result = response.json()
    assert result["runtime"]["queued_extra"] == 7 and result["runtime"]["queued_total"] == 9
    assert "最多 8 个" in result["reply"] and "9 个已排队" in result["reply"]
    assert len(port.of_kind("train")) == 1 and p._macro_queue.total() == 9


def test_new_session_does_not_reuse_id():
    from runtime.session import GameSessionController

    sessions = GameSessionController()
    a = sessions.start("same")["session_id"]
    sessions.stop()
    assert sessions.start("same")["session_id"] != a


def test_stale_client_cannot_issue_commands():
    c, p, port = cockpit()
    for token in ["", "obsolete"]:
        r = c.post("/api/command", headers={"X-SC2-Session": token}, json={"message": "前压"})
        assert r.status_code == 409 or r.json().get("ok") is False
    assert not port.submitted


def test_defend_apply_and_cancel_backlog():
    c, p, port = cockpit(None, 0)
    preview = c.post("/api/plan/advise", json={"focus": "defend"}).json()
    assert preview["proposal"]["tactic_ref"] is None
    ref = {k: preview[k] for k in ("session_id", "plan_id", "revision")}
    result = c.post("/api/plan/apply", json=ref).json()
    assert result["ok"] and p._macro_queue.total() == 1
    assert not p.executor.strategies and not port.of_kind("attack")
    original = list(port.submitted)
    assert c.post("/api/plan/apply", json=ref).json() == result
    assert original == port.submitted and p._macro_queue.total() == 1
    undone = c.post("/api/plan/rollback", json=ref).json()
    assert undone["cancelled_waiting"] == 1
    assert p._macro_queue.total() == 0 and original == port.submitted
    p.on_raw_state(raw(real_frames()[-1]))
    assert "terran/marine" not in port.type_refs("train")


def test_plan_rollback_keeps_independent_request():
    c, p, port = cockpit(None, 0)
    preview = c.post("/api/plan/advise", json={"focus": "defend"}).json()
    ref = {k: preview[k] for k in ("session_id", "plan_id", "revision")}
    c.post("/api/plan/apply", json=ref)
    c.post("/api/command", json={"message": "造三个枪兵"})
    assert p._macro_queue.total() == 4
    assert not c.post("/api/plan/rollback", json={}).json()["ok"]
    assert p._macro_queue.total() == 4
    c.post("/api/plan/rollback", json=ref)
    assert p._macro_queue.total() == 3 and not port.of_kind("cancel")


def test_retry_replays_receipt_and_different_order_needs_new_key():
    c, p, port = cockpit(None)
    headers = {"X-SC2-Request": "first"}
    body = {"message": "造十个枪兵"}
    original = c.post("/api/command", headers=headers, json=body)
    assert original.status_code == 200
    assert c.post("/api/command", headers=headers, json=body).json() == original.json()
    conflict = c.post("/api/command", headers=headers, json={"message": "前压"})
    assert conflict.status_code == 409
    assert p._macro_queue.total() == 9 and len(port.of_kind("train")) == 1
    c.post("/api/command", headers={"X-SC2-Request": "second"}, json=body).raise_for_status()
    assert p._macro_queue.total() == 19 and len(port.of_kind("train")) == 1


def test_before_actions_cannot_spend_producer_twice():
    _, p, port = cockpit(None)
    p.config.macro_enabled = True
    p.before_actions = lambda: p.runtime_handler(
        {"op": "macro_command", "command": "train_unit", "type_ref": "terran/marine", "count": 10}
    )
    p.on_raw_state(raw(real_frames()[-1]))
    assert len(port.of_kind("train")) == 1
    assert p._macro_queue.total() == 9


def test_stale_advice_after_strategy_change_is_rejected():
    c, p, port = cockpit()
    advice = c.post("/api/plan/advise", json={"focus": "defend"}).json()
    ref = {k: advice[k] for k in ("session_id", "plan_id", "revision")}
    c.post("/api/command", json={"message": "停止进攻"}).raise_for_status()
    result = c.post("/api/plan/apply", json=ref).json()
    assert not result["ok"] and "改变" in result["error"]
    assert not port.submitted and not p._macro_queue.total()
    assert p.executor.strategies["main"].status == "PAUSED"


def test_old_plan_cannot_be_undone_in_a_new_game():
    c, p, port = cockpit(None, 0)
    preview = c.post("/api/plan/advise", json={"focus": "defend"}).json()
    ref = {k: preview[k] for k in ("session_id", "plan_id", "revision")}
    assert c.post("/api/plan/apply", json=ref).json()["ok"]
    p.control.session_id = "second"
    p.on_raw_state(raw(real_frames()[0]))
    port.clear()
    c.headers["X-SC2-Session"] = "second"
    assert not c.post("/api/plan/rollback", json=ref).json()["ok"]
    assert not c.get("/api/plan/audit").json()["audit_log"]
    assert not port.submitted


def test_model_is_only_a_proposal_even_when_wrong(monkeypatch):
    class WrongModel:
        def complete(self, prompt):
            return '{"intent":"skill","skill":"bio_push"}'

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", WrongModel)
    c, p, port = cockpit(None)
    result = c.post("/api/command", json={"message": "帮我把地盘铺开一点"}).json()
    assert result["action"] == "preview" and result["skill"] == "bio_push"
    for text in ["请不要前压", "应该前压吗", "等我通知再进攻"]:
        c.post("/api/command", json={"message": text}).raise_for_status()
    assert not port.submitted and not p.executor.strategies and not p._macro_queue.total()


def test_asr_cannot_send_late_order_to_next_game(monkeypatch):
    class ASR:
        def transcribe(self, *args):
            p.control.session_id = "new"
            p.on_raw_state(raw(real_frames()[-1]))
            return "前压"

    monkeypatch.setattr(
        import_module("api.app").AppDeps, "__post_init__", lambda deps: setattr(deps, "asr_client", ASR())
    )
    c, p, port = cockpit(None)
    reply = c.post("/api/voice", json={"audio_base64": "YQ=="}).json()
    assert not reply["ok"] and "对局" in reply["error"]
    assert not port.submitted and not p.executor.strategies


def test_multiple_clear_commands_are_previewed_as_independent_items():
    c, p, port = cockpit(None)
    result = c.post("/api/command", json={"message": "先守家，然后造三个枪兵"}).json()
    assert result["action"] == "preview" and "均未执行" in result["reply"]
    first, second = result["candidates"]
    assert first["patch"]["strategy_ref"] == "hold_ramp"
    assert second["op_payload"]["count"] == 3
    assert not port.submitted and not p.executor.strategies and not p._macro_queue.total()


def test_model_cannot_add_an_unrequested_action(monkeypatch):
    class ExtraModel:
        def complete(self, prompt):
            return '{"intent":"skill","skill":"bio_push","extra":{"command":"expand"}}'

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", ExtraModel)
    c, p, port = cockpit(None)
    result = c.post("/api/command", json={"message": "帮我把地盘铺开一点"}).json()
    assert "candidate" not in result and not port.submitted and not p.executor.strategies


def test_confirmed_defense_uses_the_previewed_tactic_and_can_be_undone():
    c, p, port = cockpit(None)
    advice = c.post("/api/plan/advise", json={"focus": "defend", "message": "前压"}).json()
    assert advice["proposal"]["tactic_ref"] == "hold_ramp"
    ref = {k: advice[k] for k in ("session_id", "plan_id", "revision")}
    result = c.post("/api/plan/apply", json=ref).json()
    assert result["ok"], result
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "hold_ramp"
    assert not port.of_kind("attack")
    assert not any(u.type_ref == "terran/scv" for u in p.pool.group_units(p.config.group_id))
    undo = c.post("/api/plan/rollback", json=ref).json()
    assert undo["status"] in {"cancelled", "partial"}
    assert "main" not in p.executor.strategies
    assert not port.of_kind("move") and not port.of_kind("cancel")


def test_tactical_advice_only_receives_summary_and_cannot_write(monkeypatch):
    prompts = []

    class Advisor:
        def complete(self, prompt):
            prompts.append(prompt)
            return "先守家。"

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Advisor)
    c, p, port = cockpit(None)
    result = c.post("/api/command", json={"message": "现在应该怎么办？"}).json()
    assert result["action"] == "chat" and "人口 " in prompts[0] and "矿 " in prompts[0]
    assert p.control.session_id not in prompts[0] and "unit_ref" not in prompts[0]
    assert not port.submitted and not p.executor.strategies
