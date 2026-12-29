"""Round three: observe the actual commands that reach the port, not just the assistant text."""

import json
from dataclasses import replace
from importlib import import_module

import pytest

from game import Point2
from tests.offline.test_control_contract import cockpit
from tests.offline.test_mission import frame, mock_model, preview, request
from tests.support.repair_fixtures import raw, unit
from tests.support.snapshots import real_frames


def say(c, text, **kwargs):
    return c.post("/api/command", json={"message": text}, **kwargs).json()


def reference(data):
    return {key: data[key] for key in ("session_id", "plan_id", "revision")}


def enemy():
    return replace(unit("secret-enemy", "zerg/roach", owner=1), pos=Point2(142, 33))


def test_review_remembers_both_wait_reasons_without_changing_orders():
    c, p, port = cockpit(None)
    _, ref = preview(c, "前压")
    assert request(c, ref)["ok"]
    frame(p, 1, enemy())
    frame(p, 2)
    review = c.get("/api/review").json()
    assert review["ok"]
    events = review["events"]
    assert [e["at"] for e in events] == sorted(e["at"] for e in events)
    assert any("基地" in e["detail"] for e in events)
    assert any("运输机" in e["detail"] for e in events)
    assert "secret-enemy" not in str(review)
    reply = say(c, "刚才为什么没前压？")
    assert reply["action"] == "chat" and "运输机" in reply["reply"]
    assert not port.submitted and not p.executor.strategies


def test_replan_is_preview_only_and_rechecks_threat_at_confirmation():
    c, p, port = cockpit(None)
    _, ref = preview(c, "前压")
    request(c, ref)
    state = frame(p, 1, enemy())
    assert state["adaptation"]["reason"] and not port.submitted
    draft = say(c, "刚才为什么没前压，换个方案")
    assert "基地" in draft["reply"]
    assert draft["plan"]["mission"]["steps"][-1]["action"] == "hold"
    assert not port.submitted and p.control.runner.plan_id == ref["plan_id"]
    frame(p, 2)
    assert not request(c, reference(draft["plan"]))["ok"]
    assert p.control.runner.plan_id == ref["plan_id"] and not p.executor.strategies


def test_replace_in_flight_transfers_orders_and_keeps_manual_signal():
    c, p, port = cockpit(None)
    _, original = preview(c, "先造三个枪兵，等我通知再前压")
    request(c, original)
    frame(p, 1)
    before = list(port.submitted)
    waiting = p._macro_queue.total()
    draft = c.post("/api/plan/replan", json={"plan_id": original["plan_id"], "message": "改为守家"}).json()
    assert draft["ok"], draft
    assert [s["action"] for s in draft["mission"]["steps"]] == ["train", "wait_signal", "hold"]
    assert before == port.submitted and p._macro_queue.total() == waiting
    ref = reference(draft)
    outcome = request(c, ref)
    assert outcome["ok"] and request(c, ref) == outcome
    assert before == port.submitted and not request(c, original, "rollback")["ok"]
    assert p._macro_queue.total() == waiting
    recruits = [unit("recruit" + str(n)) for n in range(3)]
    frame(p, 2, *recruits[:1])
    frame(p, 3, *recruits)
    assert frame(p, 4, *recruits)["mission"]["status"] == "awaiting_signal"
    assert len(port.of_kind("train")) == 3 and not p.executor.strategies
    assert not request(c, original, "continue")["ok"]
    assert request(c, ref, "continue")["ok"]
    assert frame(p, 5, *recruits)["mission"]["status"] == "completed"
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "hold_ramp"


def test_confirmed_replacement_has_sole_cancellation_right():
    c, p, port = cockpit(None)
    _, original = preview(c, "先造六个枪兵，再前压")
    request(c, original)
    frame(p, 1)
    draft = say(c, "重新规划，改为守家")["plan"]
    ref = reference(draft)
    assert request(c, ref)["ok"]
    say(c, "造两个枪兵")
    assert not request(c, original, "rollback")["ok"]
    assert request(c, ref, "rollback")["cancelled_waiting"] == 4
    assert p._macro_queue.total() == 2 and len(port.of_kind("train")) == 2


def test_old_replacement_is_invalidated_by_stop():
    c, p, port = cockpit(None)
    _, original = preview(c, "前压")
    request(c, original)
    frame(p, 1)
    draft = say(c, "换个方案")["plan"]
    say(c, "停止进攻")
    assert not request(c, reference(draft))["ok"]
    assert not p.executor.strategies and not port.submitted


def test_memory_is_local_bounded_clearable_and_session_scoped(monkeypatch):
    prompts = []

    class Client:
        def complete(self, prompt):
            prompts.append(prompt)
            return "谨慎防守。"

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Client)
    c, p, port = cockpit(None)
    say(c, "记住，这局优先守住二矿")
    assert not prompts
    say(c, "现在应该怎么办？")
    assert "优先守住二矿" in prompts[-1]
    say(c, "那接下来怎么打？")
    assert "现在应该怎么办" in prompts[-1] and "谨慎防守" in prompts[-1]
    assert p.control.session_id not in prompts[-1] and not port.submitted
    for i in range(10):
        say(c, "你好" + str(i))
    saved = c.get("/api/memory").json()
    assert 0 < len(saved["turns"]) <= 6
    assert "守住二矿" in say(c, "你还记得我的要求吗？")["reply"]
    assert c.post("/api/memory/clear", json={}).json()["ok"]
    say(c, "现在应该怎么办？")
    assert "守住二矿" not in prompts[-1]
    say(c, "记住，先侦察再开矿")
    p.control.session_id = "different"
    frame(p, 2)
    c.headers["X-SC2-Session"] = "different"
    assert not c.get("/api/memory").json()["turns"]
    assert "侦察再开矿" not in say(c, "你还记得我的要求吗？")["reply"]


def test_history_has_no_command_authority_or_secret_replay():
    c, p, port = cockpit(None)
    say(c, "记住，前压")
    assert not p.executor.strategies
    say(c, "照刚才说的做")
    assert not port.submitted
    say(c, "记住，API_KEY=very-private-123")
    assert "very-private" not in str(c.get("/api/memory").json())
    assert say(c, "清空对话记忆")["ok"]
    assert not c.get("/api/memory").json()["turns"]


@pytest.mark.parametrize(
    "reply,accepted",
    [
        ({"evidence": [1], "suggestion": "等运输机到位再评估。"}, True),
        ({"evidence": [999], "suggestion": "不存在的观察。"}, False),
        ({"evidence": [1], "suggestion": "危险", "op": "attack_move"}, False),
        ({"evidence": [], "suggestion": "空引用"}, False),
    ],
)
def test_review_citations_are_checked_and_never_dispatched(monkeypatch, reply, accepted):
    prompts = mock_model(monkeypatch, reply)
    c, p, port = cockpit(None)
    frame(p, 1, enemy())
    assert not prompts
    out = say(c, "复盘一下刚才的战术")
    assert out["action"] == "chat" and "基地" in out["reply"]
    assert (reply["suggestion"] in out["reply"]) == accepted
    assert len(prompts) == 1 and "secret-enemy" not in prompts[0] and p.control.session_id not in prompts[0]
    assert not port.submitted and not p.executor.strategies


def test_clear_while_model_is_running_rejects_late_turn(monkeypatch):
    class Client:
        def complete(self, prompt):
            assert "保护二矿" in prompt
            assert c.post("/api/memory/clear", json={}).json()["ok"]
            return "这是清除前的答复"

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Client)
    c, p, port = cockpit(None)
    say(c, "记住，保护二矿")
    late = say(c, "现在应该怎么办？")
    assert not late["ok"] and "清除前的答复" not in str(late)
    assert not c.get("/api/memory").json()["turns"]
    assert not port.submitted


def test_memory_reaches_planner_without_leaking_into_public_situation(monkeypatch):
    prompts = mock_model(monkeypatch, {"summary": "慎重", "steps": [{"action": "hold"}]})
    c, p, port = cockpit(None)
    say(c, "记住，这局保住二矿")
    draft, _ = preview(c, "根据目前战况做一个稳妥的计划")
    assert "保住二矿" in prompts[-1] and "保住二矿" not in draft["mission"]["situation"]
    assert not port.submitted
    assert not c.post("/api/memory/clear", json={}, headers={"X-SC2-Session": "wrong"}).json()["ok"]
    assert c.get("/api/memory").json()["preference"]


def test_replan_discards_model_draft_when_threat_changes(monkeypatch):
    class Client:
        def complete(self, prompt):
            assert "旧方案" in prompt and "运输机" in prompt
            frame(p, 1, enemy())
            return json.dumps({"summary": "守家", "steps": [{"action": "hold"}]})

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Client)
    c, p, port = cockpit(None)
    _, ref = preview(c, "前压")
    request(c, ref)
    draft = c.post("/api/plan/replan", json={"message": "根据我的兵力，稳一点"}).json()
    assert not draft["ok"] and "期间" in draft["error"]
    assert p.control.runner.plan_id == ref["plan_id"] and not port.submitted


def test_competing_replacements_change_ownership_only_once():
    c, p, port = cockpit(None)
    _, ref = preview(c, "前压")
    request(c, ref)
    drafts = [say(c, "换个方案")["plan"] for _ in range(2)]
    assert request(c, reference(drafts[0]))["ok"]
    assert not request(c, reference(drafts[1]))["ok"]
    assert not request(c, ref)["ok"]
    assert p.control.runner.plan_id == drafts[0]["plan_id"]
    assert not port.submitted
    assert any(e["kind"] == "change" for e in c.get("/api/review").json()["events"])


def test_replan_checks_old_guards_even_after_acknowledgement():
    c, p, port = cockpit(None)
    _, ref = preview(c, "等九个枪兵，等我通知再前压")
    request(c, ref)
    frame(p, 1, unit("ninth"))
    frame(p, 2, unit("ninth"))
    request(c, ref, "continue")
    draft = say(c, "重新规划，改为守家")["plan"]
    assert [s["action"] for s in draft["mission"]["steps"]] == ["wait_units", "hold"]
    assert request(c, reference(draft))["ok"]
    state = frame(p, 3)
    assert state["mission"]["status"] == "waiting" and not p.executor.strategies
    assert not port.submitted


def test_refuse_duplicate_order_and_transfer_its_original_timeout():
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造三个枪兵再前压")
    request(c, ref)
    frame(p, 239)
    before = len(port.of_kind("train"))
    assert "重复" in say(c, "重新规划，造三个枪兵再守家")["reply"]
    draft = say(c, "重新规划，改为守家")["plan"]
    assert draft["mission"]["change"]["submitted"] == before
    assert request(c, reference(draft))["ok"]
    assert frame(p, 240)["mission"]["status"] == "expired"
    assert len(port.of_kind("train")) == before and not p._macro_queue.total()


def test_blocked_supply_adds_one_step_without_reordering_old_signal():
    c, p, port = cockpit(None)
    original = real_frames()[-1]
    player = original.players[0]
    changed = replace(
        original,
        seq=original.seq + 1,
        game_time=original.game_time + 1,
        players={**original.players, 0: replace(player, supply_cap=player.supply_used)},
    )
    p.on_raw_state(raw(changed))
    _, ref = preview(c, "等两人口，再造一个枪兵，等我通知再前压")
    request(c, ref)
    draft = say(c, "换个方案")
    assert draft.get("plan"), draft
    assert [s["action"] for s in draft["plan"]["mission"]["steps"]] == [
        "supply",
        "wait_supply",
        "train",
        "wait_signal",
        "push",
    ]
    assert request(c, reference(draft["plan"]))["ok"]
    assert not port.submitted


def test_review_is_bounded_and_postgame_read_only():
    c, p, port = cockpit(None)
    first = frame(p, 1, enemy())
    count = len(first["review_events"])
    assert len(frame(p, 2, enemy())["review_events"]) == count
    for i in range(3, 33):
        frame(p, i, *([enemy()] if i % 2 else []))
    assert len(first["review_events"]) == count
    p.latest_state = {**p.latest_state, "running": False}
    data = c.get("/api/review").json()
    assert len(data["events"]) == 32 and "已结束" in data["summary"]
    assert "去向未知" in data["summary"] and data["adaptation"] is None
    assert not c.post("/api/plan/replan", json={}).json()["ok"]
    assert not port.submitted


def test_proactive_replan_after_tactic_already_started():
    c, p, port = cockpit(None)
    _, ref = preview(c, "前压")
    request(c, ref)
    ship = unit("ship", "terran/medivac")
    assert frame(p, 1, ship)["mission"]["status"] == "completed"
    state = frame(p, 2, ship, enemy())
    assert state["adaptation"]["goal"] == "守家"
    draft = say(c, "换个方案")["plan"]
    assert draft["mission"]["change"]["active_tactic"]
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "bio_push"
    assert request(c, reference(draft))["ok"]
    frame(p, 3, ship, enemy())
    assert p.executor.strategies["main"].ir.source["strategy_id"] == "hold_ramp"


def test_model_replan_gets_events_but_cannot_use_memory_to_launch_attack(monkeypatch):
    prompts = mock_model(monkeypatch, {"summary": "进攻", "steps": [{"action": "push"}]})
    c, p, port = cockpit(None)
    say(c, "记住，前压")
    _, ref = preview(c, "等我通知再守家")
    request(c, ref)
    assert not c.post("/api/plan/replan", json={}, headers={"X-SC2-Session": "stale"}).json()["ok"]
    assert not prompts
    result = say(c, "换个方案")
    assert "授权" in result["reply"] and "plan" not in result
    assert "最近观察" in prompts[-1] and "本局偏好" in prompts[-1]
    assert p.control.runner.status == "awaiting_signal" and not port.submitted


def test_failed_preview_does_not_invalidate_real_plan():
    c, p, port = cockpit(None)
    _, ref = preview(c, "等我通知再守家")
    request(c, ref)
    assert not c.post("/api/plan/replan", json={"plan_id": "bogus", "message": "前压"}).json()["ok"]
    assert not c.post("/api/plan/replan", json={"message": "再安排一下"}).json()["ok"]
    assert request(c, ref, "continue")["ok"] and not port.submitted
