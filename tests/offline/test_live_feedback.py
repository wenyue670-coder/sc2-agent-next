"""Regressions observed in live, stepped games against the SC2 computer."""

import json
from dataclasses import replace

import pytest

from agent.mission_planner import requested_batch
from api.dialogue import highlights, insight
from core.strategy_policy import strategy_macro
from planning.battlefield import brief
from runtime.macro import MacroConfig, plan_macro
from tests.offline.test_control_contract import cockpit
from tests.offline.test_mission import frame, mock_model, preview, request
from tests.offline.test_review_dialogue import reference, say
from tests.runtime.test_adaptive_battle import mixed_world
from tests.support.repair_fixtures import building, raw, unit
from tests.support.snapshots import real_frames
from tools.llm_match import CHANGE, marine_plan


def train(n):
    return {"action": "train", "type_ref": "terran/marine", "count": n}


def test_current_advice_is_not_diverted_into_history(monkeypatch):
    prompts = mock_model(monkeypatch, {"reply": "建议等待空闲兵营"})
    c, p, port = cockpit(None)
    say(c, "记住，这局小批增援")
    for text in ("结合我刚才的偏好，现在应该怎么办？当前进攻的主要瓶颈是什么？", "根据我的偏好，现在应该怎么办？"):
        answer = say(c, text)
        assert answer["action"] == "chat" and "事件编号" not in prompts[-1]
        assert "空闲" in prompts[-1] and "小批增援" in prompts[-1]
    assert len(prompts) == 2 and not port.submitted


def test_event_selection_preserves_phase_change_under_contact_churn():
    c, p, port = cockpit()
    for n in range(1, 10):
        frame(p, n, unit("scout", "zerg/roach" if n % 2 else "zerg/zergling", owner=1))
    events = c.get("/api/review").json()["events"]
    assert len([e for e in events if e["kind"] == "contact"]) == 1
    many = events + [{"kind": "contact", "id": 50 + i, "at": 430 + i, "detail": "敌人"} for i in range(12)]
    selected = highlights(many)
    assert len(selected) == 6 and any(e["kind"] == "tactic" for e in selected)
    assert selected[-1]["id"] == 61


@pytest.mark.parametrize(
    "extra,ok",
    [
        ({}, True),
        ({"strategy_name": "sustain_push", "phase": "attack", "run_state": "RUNNING"}, True),
        ({"op": "execute_plan"}, False),
        ({"phase": {"action": "push"}}, False),
    ],
)
def test_debrief_accepts_all_six_real_citations_but_no_actions(extra, ok):
    events = [{"id": k, "at": k + 200, "kind": "army", "detail": "净变化"} for k in range(20, 26)]

    class Model:
        def complete(self, prompt):
            assert "当前快照" in prompt and "当前有4座兵营" in prompt
            return json.dumps({"evidence": list(range(20, 26)), "suggestion": "增援", **extra})

    result = insight(Model(), events, "复盘", "", "当前有4座兵营")
    assert ("增援" in result) == ok


@pytest.mark.parametrize(
    "actions,ok",
    [([train(1)], True), ([train(2)], False), ([train(2), train(1)], False), ([train(1), {"action": "hold"}], False)],
)
def test_resize_changes_only_second_batch(monkeypatch, actions, ok):
    mock_model(monkeypatch, {"summary": "后续调整", "steps": actions})
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造两个枪兵，再造两个枪兵")
    assert request(c, ref)["ok"]
    before = len(port.of_kind("train"))
    draft = c.post("/api/plan/replan", json={"message": CHANGE, "plan_id": ref["plan_id"]}).json()
    assert draft["ok"] == ok
    if ok:
        assert marine_plan(draft, [2, 1])
        assert request(c, reference(draft))["ok"]
        assert len(port.of_kind("train")) == before
        recruits = [unit("mnew" + str(n)) for n in range(3)]
        for t in range(1, 7):
            state = frame(p, t, *recruits[: len(port.of_kind("train"))])
        assert state["mission"]["status"] == "completed"
        assert len(port.of_kind("train")) == 3
    else:
        assert p.control.runner.plan_id == ref["plan_id"] and len(port.of_kind("train")) == before


def test_typed_batch_intent_and_scenario_boundaries():
    assert requested_batch("把下一批改成3名枪兵", "terran").count == 3
    assert not requested_batch("再造两个枪兵", "terran")
    candidate = {
        "ok": True,
        "mission": {"source": "model", "steps": [train(2), {"action": "wait_supply", "count": 2}, train(2)]},
    }
    assert marine_plan(candidate, [2, 2])
    candidate["mission"]["steps"].append({"action": "push"})
    assert not marine_plan(candidate, [2, 2])


def test_existing_producer_queue_cannot_complete_new_order_early():
    c, p, port = cockpit(None)
    s = real_frames()[-1]
    bar = next(b for b in s.buildings if b.type_ref == "terran/barracks")
    busy = replace(bar, building_ref="other", production={"queue": ["BARRACKSTRAIN_MARINE"]})
    current = p.on_raw_state(
        raw(replace(s, game_time=s.game_time + 0.5, seq=s.seq + 1, buildings=(*s.buildings, busy)))
    )
    assert "已完工兵营 2 座，其中空闲 1 座" in brief(current)
    assert "耗气为 0" in brief(current)
    _, ref = preview(c, "先造一个枪兵，等我通知再守家")
    assert request(c, ref)["ok"]
    first = frame(p, 2, unit("older"))["mission"]
    assert first["index"] == 0 and first["steps"][0]["observed"] == 0
    assert first["steps"][0]["prior_training"] == 1
    second = frame(p, 3, unit("older"), unit("new"))["mission"]
    assert second["index"] == 1 and len(port.of_kind("train")) == 1


def test_addon_cooldown_applies_only_to_submitted_producer():
    c, p, port = cockpit(None)
    world = mixed_world(bound=False)
    world = replace(world, buildings=tuple(b for b in world.buildings if "tech_lab" not in b.type_ref))

    def candidate(t):
        config = MacroConfig(
            worker_target=0,
            army_target=20,
            mineral_only=True,
            adaptive_training=True,
            infantry_anti_armor=True,
            recent_addon_hosts=p.control.recent_addon_hosts(t),
        )
        return plan_macro(replace(world, game_time=t), p.catalog, config)

    def labs(actions):
        return [i for i in actions if i.type_ref == "terran/barracks_tech_lab"]

    first = candidate(240)
    p.control.record_macro(first, 240)
    second = candidate(243)
    assert labs(first)[0].unit_refs != labs(second)[0].unit_refs
    p.control.record_macro(second, 243)
    third = candidate(245)
    assert not labs(third) and any(i.type_ref == "terran/marine" for i in third)
    assert labs(candidate(271))


@pytest.mark.parametrize("ready,buffer", [(0, 4), (2, 4), (4, 8), (7, 12)])
def test_supply_reservation_follows_only_ready_capacity(ready, buffer):
    _, pipeline, _ = cockpit()
    gs = mixed_world()
    bars = [building(str(i), "terran/barracks") for i in range(ready)]
    bars.append(building("foundation", "terran/barracks", progress=0.3))
    world = replace(gs, buildings=tuple(bars))
    live = pipeline.executor.strategies["main"]
    assert strategy_macro(MacroConfig(), "sustain_push", world, live).supply_buffer == buffer
    assert strategy_macro(MacroConfig(), "hold_ramp", world, live).supply_buffer == 2
