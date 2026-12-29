"""Plans cross the HTTP, pipeline and observation boundaries. No SC2 process or API key needed."""

import json
from dataclasses import replace
from importlib import import_module

import pytest

from tests.offline.test_control_contract import cockpit
from tests.support.repair_fixtures import raw, unit
from tests.support.snapshots import real_frames


def preview(c, message):
    response = c.post("/api/plan/advise", json={"mode": "mission", "message": message}).json()
    assert response.get("ok") and response.get("mission"), response
    return response, {k: response[k] for k in ("session_id", "plan_id", "revision")}


def request(c, ref, action="apply"):
    return c.post("/api/plan/" + action, json=ref).json()


def frame(p, seconds, *more):
    original = real_frames()[-1]
    return p.on_raw_state(
        raw(
            replace(
                original,
                seq=original.seq + seconds,
                game_time=original.game_time + seconds,
                units=original.units + more,
            )
        )
    )


def mock_model(monkeypatch, output):
    prompts = []

    class Model:
        def complete(self, prompt):
            prompts.append(prompt)
            return json.dumps(output, ensure_ascii=False)

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Model)
    return prompts


def test_wait_for_observed_unit_then_signal_and_only_then_change_strategy():
    c, p, port = cockpit(None)
    advised, ref = preview(c, "先造一个枪兵，等我通知再守家")
    assert [s["action"] for s in advised["mission"]["steps"]] == ["train", "wait_signal", "hold"]
    assert not port.submitted
    result = request(c, ref)
    assert result["ok"] and request(c, ref) == result
    assert len(port.of_kind("train")) == 1 and not p.executor.strategies
    assert not request(c, ref, "continue")["ok"]
    assert frame(p, 1)["mission"]["steps"][0]["status"] == "waiting"
    assert not p.executor.strategies and len(port.of_kind("train")) == 1
    marine = unit("arrival")
    frame(p, 2, marine)
    status = frame(p, 3, marine)["mission"]
    assert status["status"] == "awaiting_signal" and status["steps"][0]["status"] == "observed"
    assert not p.executor.strategies
    assert request(c, ref, "continue")["ok"]
    assert not request(c, ref, "continue")["ok"]
    latest = frame(p, 4, marine)
    assert latest["mission"]["status"] == "completed"
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "hold_ramp"
    assert len(port.of_kind("train")) == 1
    assert request(c, ref, "rollback")["status"] == "partial"
    assert "main" not in p.executor.strategies


def test_rollback_while_waiting_does_not_drop_manual_production():
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造三个枪兵，再守家")
    assert request(c, ref)["ok"]
    c.post("/api/command", json={"message": "造两个枪兵"})
    assert p._macro_queue.total() == 4
    result = request(c, ref, "rollback")
    assert result["cancelled_waiting"] == 2 and p._macro_queue.total() == 2
    assert request(c, ref, "rollback") == result
    assert frame(p, 1)["mission"]["status"] == "cancelled"
    assert not p.executor.strategies


def test_stop_while_waiting_prevents_late_attack():
    c, p, port = cockpit(None)
    _, ref = preview(c, "等我通知再前压")
    assert request(c, ref)["ok"]
    assert request(c, ref, "continue")["ok"]
    c.post("/api/command", json={"message": "停止进攻"}).raise_for_status()
    state = frame(p, 1, unit("ship", "terran/medivac"))
    assert state["mission"]["status"] == "interrupted"
    assert not p.executor.strategies and not port.of_kind("attack")


def test_plan_is_cancelled_on_timeout_not_reissued():
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造三个枪兵，再守家")
    assert request(c, ref)["ok"]
    state = frame(p, 400)
    assert state["mission"]["status"] == "expired"
    assert p._macro_queue.total() == 0 and len(port.of_kind("train")) == 1
    assert not p.executor.strategies


def test_model_context_contains_composition_remembers_fog_and_omits_ids(monkeypatch):
    prompts = mock_model(
        monkeypatch,
        {
            "summary": "先补可用兵力。",
            "steps": [{"action": "train", "type_ref": "terran/marine", "count": 2}, {"action": "hold"}],
        },
    )
    c, p, port = cockpit(None)
    foe = unit("sensitive-id", "zerg/roach", owner=1)
    frame(p, 1, foe)
    frame(p, 5)
    data, ref = preview(c, "希望稳住阵线，安排一套补兵防守计划")
    assert data["mission"]["source"] == "model"
    assert len(prompts) == 1
    assert "terran/barracks" in prompts[0] and "zerg/roach" in prompts[0]
    assert "sensitive-id" not in prompts[0] and ref["session_id"] not in prompts[0]
    assert "上次" in prompts[0] and "4 秒" in prompts[0]
    assert not port.submitted and request(c, ref)["ok"] and len(prompts) == 1


@pytest.mark.parametrize(
    "step",
    [
        {"action": "train", "type_ref": "zerg/roach", "count": 2},
        {"action": "train", "type_ref": "terran/marine", "count": -1},
        {"action": "train", "type_ref": "terran/marine", "count": True},
        {"action": "hold", "op": "attack_move"},
        {"action": "push"},
        {"action": "shell"},
    ],
)
def test_bad_or_unrequested_actions_never_get_a_reference(monkeypatch, step):
    mock_model(monkeypatch, {"summary": "测试", "steps": [step]})
    c, p, port = cockpit(None)
    data = c.post("/api/plan/advise", json={"mode": "mission", "message": "我需要一个防守计划"}).json()
    assert "plan_id" not in data and not data["ok"] and data["error"]
    assert not port.submitted and not p.executor.strategies


def test_attack_waits_for_clear_base_and_unleased_force():
    c, p, port = cockpit(None)
    _, ref = preview(c, "等我通知再前压")
    assert request(c, ref)["ok"] and request(c, ref, "continue")["ok"]
    from game import Point2

    enemy = replace(unit("foe", "zerg/roach", owner=1), pos=Point2(142, 33))
    ship = unit("ship", "terran/medivac")
    current = frame(p, 1, enemy, ship)
    assert current["battlefield"]["near_base"] == 1
    assert "基地" in current["mission"]["message"] and not p.executor.strategies
    p.pool.user_takeover("ship")
    assert "运输机 0/1" in frame(p, 2, ship)["mission"]["message"]
    assert not port.of_kind("attack")
    other = unit("second", "terran/medivac")
    result = frame(p, 3, ship, other)
    assert result["mission"]["status"] == "completed"
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "bio_push"


def test_plan_preview_expires_and_conflicts_do_not_replace_running_steps():
    c, p, port = cockpit(None)
    _, old = preview(c, "先造两个枪兵，再守家")
    frame(p, 65)
    assert not request(c, old)["ok"] and not port.submitted
    _, a = preview(c, "等我通知再前压")
    _, b = preview(c, "先造两个枪兵，再守家")
    assert request(c, a)["ok"] and not request(c, b)["ok"]
    assert frame(p, 66)["mission"]["plan_id"] == a["plan_id"]
    assert not request(c, b, "continue")["ok"]
    assert not port.submitted


def test_direct_strategy_change_interrupts_task_including_queued_orders():
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造三个枪兵，等我通知再前压")
    assert request(c, ref)["ok"]
    assert c.post("/api/command", json={"message": "守家"}).json()["ok"]
    assert frame(p, 1)["mission"]["status"] == "interrupted"
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "hold_ramp"
    assert p._macro_queue.total() == 0 and len(port.of_kind("train")) == 1


def test_correlated_driver_failure_stops_without_retry():
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造三个枪兵，再守家")
    assert request(c, ref)["ok"]
    sent = port.of_kind("train")[0]
    port.apply_errors.append({"intent_id": sent.intent_id, "reason": "测试拒绝"})
    current = frame(p, 1)
    assert current["mission"]["status"] == "failed" and "测试拒绝" in current["mission"]["message"]
    assert not p._macro_queue.total() and not p.executor.strategies
    assert len(port.of_kind("train")) == 1


def test_explicit_wait_for_army_count_is_a_threshold_not_a_purchase():
    c, p, port = cockpit(None)
    msg = "规划：等到九个枪兵再守家"
    reply = c.post("/api/command", json={"message": msg}).json()
    assert reply["action"] == "preview" and reply["plan"]["mission"]["steps"][0]["count"] == 9
    ref = {k: reply["plan"][k] for k in ("session_id", "plan_id", "revision")}
    assert request(c, ref)["ok"]
    assert "8 / 9" in frame(p, 1)["mission"]["message"]
    assert not port.submitted
    frame(p, 2, unit("arrived"))
    assert frame(p, 3, unit("arrived"))["mission"]["status"] == "completed"
    assert not port.of_kind("train")


def test_advisor_receives_observed_and_historical_facts_only(monkeypatch):
    prompts = mock_model(monkeypatch, {"reply": "守家"})
    c, p, port = cockpit()
    foe = unit("enemy-secret", "zerg/roach", owner=1)
    frame(p, 1, foe)
    frame(p, 9)
    c.post("/api/command", json={"message": "现在应该怎么办？"}).raise_for_status()
    assert "sustain_push" in prompts[-1] and "上次目击" in prompts[-1]
    assert "净变化" in prompts[-1] and "enemy-secret" not in prompts[-1]
    frame(p, 63)
    c.post("/api/command", json={"message": "现在应该怎么办？"}).raise_for_status()
    assert "上次目击" not in prompts[-1]


def test_wrong_model_count_cannot_be_confirmed(monkeypatch):
    mock_model(
        monkeypatch,
        {
            "summary": "建议",
            "steps": [{"action": "train", "count": 18, "type_ref": "terran/marine"}, {"action": "hold"}],
        },
    )
    c, p, port = cockpit(None)
    reply = c.post("/api/plan/advise", json={"mode": "mission", "message": "先稳住战线，造两个枪兵，再守家"}).json()
    assert not reply["ok"] and "plan_id" not in reply and "数量" in reply["error"]
    assert not port.submitted


def test_bare_tactical_goal_cannot_activate_earlier_attack(monkeypatch):
    mock_model(monkeypatch, {"summary": "建议", "steps": [{"action": "push"}]})
    c, p, port = cockpit(None)
    result = c.post("/api/plan/advise", json={"mode": "mission", "message": "对方进攻时保护我的基地"}).json()
    assert not result["ok"] and "plan_id" not in result and not port.submitted


def test_earlier_condition_is_rechecked_at_actual_dispatch():
    c, p, port = cockpit(None)
    _, ref = preview(c, "等九个枪兵，等我通知再守家")
    assert request(c, ref)["ok"]
    frame(p, 1, unit("ninth"))
    frame(p, 2, unit("ninth"))
    assert request(c, ref, "continue")["ok"]
    assert "条件已变化" in frame(p, 3)["mission"]["message"]
    assert not p.executor.strategies
    assert frame(p, 4, unit("replacement"))["mission"]["status"] == "completed"


def test_model_plan_executes_on_new_observations_without_replanning(monkeypatch):
    prompts = mock_model(
        monkeypatch,
        {
            "summary": "已有空闲兵营，先补两名枪兵再切换防守。",
            "steps": [{"action": "train", "count": 2, "type_ref": "terran/marine"}, {"action": "hold"}],
        },
    )
    c, p, port = cockpit(None)
    answer = c.post("/api/command", json={"message": "规划：请根据当前兵力安排稳健的防守"}).json()
    assert not port.submitted and answer["plan"]["mission"]["source"] == "model"
    ref = {k: answer["plan"][k] for k in ("session_id", "revision", "plan_id")}
    assert request(c, ref)["ok"]
    frame(p, 1, unit("one"))
    assert len(port.of_kind("train")) == 2
    frame(p, 2, unit("one"))
    assert not p.executor.strategies
    frame(p, 3, unit("one"), unit("two"))
    state = frame(p, 4, unit("one"), unit("two"))
    assert state["mission"]["status"] == "completed"
    assert len(prompts) == 1 and p.executor.strategies["main"].ir.source["strategy_id"] == "hold_ramp"


def test_late_generated_mission_after_new_session_has_no_confirmable_ref(monkeypatch):
    class Delayed:
        def complete(self, prompt):
            p.control.session_id = "replacement"
            frame(p, 1)
            return '{"summary":"防守","steps":[{"action":"hold"}]}'

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Delayed)
    c, p, port = cockpit(None)
    reply = c.post("/api/plan/advise", json={"mode": "mission", "message": "制定一份稳健防守计划"}).json()
    assert not reply["ok"] and "plan_id" not in reply and not p.executor.strategies and not port.submitted


def test_auto_workbench_does_not_drop_a_second_step():
    c, p, port = cockpit(None)
    reply = c.post("/api/plan/advise", json={"message": "先补人口，再造两个枪兵"}).json()
    assert [step["action"] for step in reply["mission"]["steps"]] == ["supply", "train"]
    assert not port.submitted


def test_free_form_sequence_uses_model_but_a_single_order_stays_local(monkeypatch):
    prompts = mock_model(
        monkeypatch,
        {
            "summary": "稳住战线",
            "steps": [{"action": "hold"}, {"action": "train", "type_ref": "terran/marine", "count": 2}],
        },
    )
    c, p, port = cockpit(None)
    response = c.post("/api/command", json={"message": "先把家里稳住，然后再补一小波步兵"}).json()
    assert response["plan"]["mission"]["source"] == "model" and not port.submitted
    direct = c.post("/api/command", json={"message": "再造两个枪兵"}).json()
    assert direct["ok"] and len(port.of_kind("train")) == 1 and len(prompts) == 1
