"""Realtime command, constrained model planning, stale decisions and early defense."""

import json
import time
from importlib import import_module
from threading import Event

import pytest

from agent.mission_planner import propose
from api.quick_advice import consult, current, options
from core.strategy_policy import strategy_macro
from game import Point2
from planning.forecast import Forecast
from runtime.macro import MacroConfig
from tests.offline.test_control_contract import cockpit
from tests.offline.test_live_feedback import train
from tests.offline.test_mission import frame, preview, request
from tests.offline.test_review_dialogue import reference
from tests.runtime.test_adaptive_battle import decide, runtime, soldier
from tests.support.repair_fixtures import building, state, unit
from tools.llm_match import CHANGE, GOALS, marine_plan


class Fixed:
    def __init__(self, data):
        self.data = data
        self.prompts = []

    def complete(self, prompt):
        self.prompts.append(prompt)
        return json.dumps(self.data, ensure_ascii=False)


def test_opening_reservation_only_in_adaptive_production_until_depot():
    config = MacroConfig(race="terran")
    f = Forecast()
    gs = state(used=13, cap=15, minerals=75, t=10)
    prediction = f.observe(gs)
    assert strategy_macro(config, "sustain_push", gs, runtime(), forecast=prediction).worker_target == 0
    assert "预留" in prediction["adjustment"]
    assert strategy_macro(config, "hold_ramp", gs, runtime(), forecast=prediction) == config
    assert (
        strategy_macro(
            config, "sustain_push", gs, runtime(), forecast=prediction, adaptive_production=False
        ).worker_target
        == config.worker_target
    )
    depot = building("d", "terran/supply_depot", progress=0.1)
    gs = state(t=12, used=13, cap=15, minerals=0, buildings=[depot])
    assert (
        strategy_macro(config, "sustain_push", gs, runtime(), forecast=f.observe(gs)).worker_target
        == config.worker_target
    )


def test_trend_credits_only_depots_arriving_before_cap_and_resets_on_gap():
    f = Forecast()
    for t in range(11):
        gs = state(t=t, used=30 + t // 2, cap=41)
        outlook = f.observe(gs)
    assert outlook["supply_eta"] == 12
    raised = strategy_macro(MacroConfig(race="terran"), "sustain_push", gs, runtime(), forecast=outlook)
    assert raised.supply_buffer == 15
    fit = f.observe(state(t=10, used=35, cap=42, buildings=[building("d", "terran/supply_depot", progress=0.8)]))
    assert fit["depot_eta"] == 5 and fit["supply_eta"] == 30
    late = f.observe(state(t=10, used=35, cap=41, buildings=[building("d", "terran/supply_depot", progress=0.1)]))
    assert late["supply_eta"] == 12 and late["depot_eta"] == 19
    assert f.observe(state(t=16, used=39, cap=41))["supply_eta"] is None
    assert f.observe(state(t=0, used=39, cap=41))["demand"] == 0


def test_visible_track_stops_at_fog_and_is_not_a_permanent_attack_order():
    f = Forecast()
    base = building("cc", "terran/command_center")

    def view(t, x):
        return f.observe(state(t=t, buildings=[base], units=[unit("e", owner=1, x=x)] if x else []))

    assert not view(1, 55)["inbound"]
    assert view(3, 47)["inbound"] == 1
    assert not view(4, None)["inbound"] and not view(5, 43)["inbound"]
    assert not view(7, 50)["inbound"]


def test_only_confirmed_armed_group_triggers_early_defense():
    s = runtime()
    front = [soldier(str(i), x=100, y=100) for i in range(8)]

    def seen(t, x, n=3):
        return decide(s, t, front, [soldier(f"e{i}", owner=1, x=x, dps=30) for i in range(n)])

    assert seen(0, 46)["_battle_target"] != Point2(0, 0)
    assert seen(2, 38)["_battle_target"] == Point2(0, 0)
    assert s.variables["_battle"]["decision"]["early_defense"]
    assert seen(3, 39, 1)["_battle_target"] != Point2(0, 0)
    assert seen(4, 37)["_battle_target"] != Point2(0, 0)
    assert seen(5, 35, 0)["_battle_target"] != Point2(0, 0)


@pytest.mark.parametrize(
    "timing,actions",
    [("later", ["train", "wait_supply", "train"]), ("each", ["wait_supply", "train"] * 2), ("queue", ["train"] * 2)],
)
def test_fixed_batches_only_model_selects_timing(timing, actions):
    client = Fixed({"timing": timing, "summary": "首批2枪兵可立即训练"})
    mission, source = propose(GOALS["adjust"], "terran", "战况", client)
    assert source == "model" and len(client.prompts) == 1
    assert "空闲产能" in mission.summary and "立即训练" not in mission.summary
    plain, _ = propose(GOALS["adjust"], "terran", "战况", Fixed({"timing": timing}))
    assert mission == plain
    assert [s.action for s in mission.steps] == actions
    assert all(s.count == 2 for s in mission.steps)
    assert "战况" in client.prompts[0] and "wait_signal" not in client.prompts[0]
    local, source = propose("分三批训练枪兵，每批两名", "terran", "", client)
    assert source == "local" and len(client.prompts) == 1 and len(local.steps) == 3


@pytest.mark.parametrize("data", [{"timing": "attack"}, {"timing": "queue", "steps": [train(8)]}, {"timing": False}])
def test_reject_malformed_timing_or_unauthorized_orders(data):
    with pytest.raises(ValueError):
        propose(GOALS["adjust"], "terran", "", Fixed({"summary": "无效", **data}))
    with pytest.raises(ValueError):
        propose("分两批训练枪兵，每批三名。只安排这三批", "terran", "", None)


def test_only_normalize_duplicate_unit_on_supply_wait():
    wait = {"action": "wait_supply", "count": 2, "type_ref": "terran/marine"}

    def read(condition):
        return propose(
            "结合战局增援枪兵", "terran", "", Fixed({"summary": "测试", "steps": [train(2), condition, train(2)]})
        )[0]

    assert read(wait).steps[1].type_ref is None
    for extra in ({"type_ref": "terran/scv"}, {"count": True}, {"op": "push"}, {"action": "wait_minerals"}):
        with pytest.raises(ValueError):
            read({**wait, **extra})


def test_local_resize_preserves_wait_and_current_order():
    c, p, port = cockpit(None)
    _, ref = preview(c, "先造两个枪兵，等有两人口，再造两个枪兵")
    assert request(c, ref)["ok"]
    before = list(port.submitted)

    def resize(text):
        return c.post("/api/plan/replan", json={"quick": True, "plan_id": ref["plan_id"], "message": text}).json()

    assert not resize("不要" + CHANGE)["ok"] and not resize(CHANGE + "再进攻")["ok"]
    draft = resize(CHANGE)
    assert marine_plan(draft, [2, 1], resize=True) and not marine_plan(draft, [2, 1])
    assert draft["mission"]["steps"][1]["action"] == "wait_supply"
    assert before == port.submitted and request(c, reference(draft))["ok"]
    assert before == port.submitted


def test_real_245_second_unsupported_supply_bottleneck_rejected():
    snapshot = {
        "game_time": 245,
        "players": {"0": {"supply_used": 41, "supply_cap": 55}},
        "battlefield": {"tactics": [{"stage": "retreat", "status": "RUNNING"}], "army": 17},
        "forecast": {"demand": 5, "supply_eta": None},
    }
    assert "撤退" in current(snapshot) and "supply" not in options(snapshot)
    for bad in (["supply"], ["queue"], ["retreat", "supply"], ["retreat", {}], []):
        assert not consult(Fixed({"priorities": bad}), snapshot, "", "怎么办")
    assert "撤退" in consult(Fixed({"priorities": ["retreat", "scout"]}), snapshot, "", "怎么办")
    snapshot["forecast"]["inbound"] = 2
    assert not consult(Fixed({"priorities": ["scout"]}), snapshot, "", "怎么办")
    assert "防线" in consult(Fixed({"priorities": ["defend"]}), snapshot, "", "怎么办")


def quick(c, text="现在怎么办？", path="command"):
    return c.post("/api/" + path, json={"quick": True, "message": text}).json()


@pytest.mark.parametrize(
    "case", ["answer", "clear", "changed", "session", "expired", "failure", "invalid", "preference"]
)
def test_slow_advice_cannot_hold_a_tick_or_reach_another_game(monkeypatch, case):
    called, release, finished = Event(), Event(), Event()
    prompts = []

    class Slow:
        def complete(self, prompt):
            prompts.append(prompt)
            called.set()
            try:
                assert release.wait(5)
                if case == "failure":
                    raise TimeoutError
                if case == "invalid":
                    return '{"priorities":["check"],"op":"train"}'
                return json.dumps({"priorities": [chosen]})
            finally:
                finished.set()

    monkeypatch.setenv("OPENAI_API_KEY", "stub")
    monkeypatch.setattr(import_module("api.app"), "OpenAICompatibleLLMClient", Slow)
    c, p, port = cockpit(None)
    chosen = next(iter(options(c.get("/api/state").json())))
    quick(c, "记住，小批增援")
    answer = quick(c)
    try:
        assert called.wait(1) and not finished.is_set()
        assert "人口" in answer["reply"] and "小批增援" in prompts[0]
        assert p.control.session_id not in prompts[0]
        path = "/api/advice/" + answer["advice_id"]
        assert quick(c)["advice_id"] == answer["advice_id"]
        assert "advice_id" not in quick(c, "请复盘战术")
        assert c.get(path).json()["status"] == "pending"
        assert c.get(path, headers={"X-SC2-Session": "other"}).json() == {"status": "expired"}
        assert c.get(path + "missing").json() == {"status": "expired"}
        assert not port.submitted and len(prompts) == 1
        if case == "clear":
            assert c.post("/api/memory/clear", json={}).json()["ok"]
        elif case == "session":
            p.control.session_id = "new-session"
        elif case == "changed":
            p.control.revision += 1
        elif case == "preference":
            quick(c, "记住，优先守家")
        frame(p, 36 if case == "expired" else 1)
        assert not finished.is_set()
    finally:
        release.set()
    assert finished.wait(1)
    for _ in range(40):
        result = c.get(path).json()
        if result["status"] != "pending":
            break
        time.sleep(0.01)
    if case in ("clear", "session", "preference"):
        assert result == {"status": "expired"}
    elif case in ("changed", "expired"):
        assert result["status"] == "stale" and "人口" in result["reply"]
    elif case in ("failure", "invalid"):
        assert result["status"] == "unavailable"
    else:
        assert result["status"] == "ready" and "依据" in result["reply"]
    assert not port.submitted


def test_quick_is_opt_in_read_only_and_model_optional(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    c, p, port = cockpit(None)
    for path in ("voice", "command"):
        result = quick(c, path=path)
        assert "人口" in result["reply"] and "advice_id" not in result
    assert "密钥" in quick(c, "我的密码泄漏了怎么办？")["reply"]
    assert "advice_id" not in quick(c, "复盘刚才的进攻")
    assert not port.submitted


def test_no_model_or_invalid_batch_never_falls_through_to_immediate_production(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    c, p, port = cockpit(None)
    for goal in (GOALS["adjust"], "分五批训练枪兵，每批两名"):
        result = quick(c, goal)
        assert result["action"] == "chat" and "没有执行" in result["reply"]
    assert quick(c, "分两批训练枪兵，每批两名")["action"] == "preview"
    assert not port.submitted and not p._macro_queue.total()


@pytest.mark.parametrize("timeout", [False, True])
def test_empty_or_timed_out_timing_only_offers_conservative_local_preview(timeout):
    class Missing:
        def complete(self, prompt):
            if timeout:
                raise TimeoutError
            return ""

    mission, source = propose(GOALS["adjust"], "terran", "", Missing())
    assert source == "local" and "仍需确认" in mission.summary
    assert [s.action for s in mission.steps] == ["wait_supply", "train"] * 2
    assert not marine_plan({"ok": True, "mission": {"source": source, "steps": mission.model_dump()["steps"]}}, [2, 2])
    with pytest.raises(ValueError, match="需要澄清"):
        propose(GOALS["adjust"], "terran", "", Fixed({"clarify": "哪个兵营？"}))


def test_long_push_warns_without_redirecting_or_claiming_a_stall():
    predictor = Forecast()
    facts = {"army": 56, "tactics": [{"name": "sustain_push", "stage": "attack", "status": "RUNNING"}]}

    def sample(t, minerals):
        outlook = {}
        predictor.check_push(t, minerals, facts, outlook)
        return outlook

    assert not sample(540.18, 1555)
    assert not sample(599.18, 2135)
    notice = sample(600.18, 2135)
    assert notice["check_progress"] and "580" in notice["summary"]
    assert "verify" in options({"forecast": notice, "battlefield": facts})
    assert sample(660.18, 2720)["check_progress"]
    facts["tactics"][0]["stage"] = "retreat"
    assert not sample(661, 2850)
    facts["tactics"][0]["stage"] = "attack"
    assert not sample(680, 3200)
    facts["army"] = 57
    assert not sample(755, 3800)
    assert not sample(820, 3900)
    assert not sample(2, 5000)
