"""Exercise real receipts, strategy memory and macro priorities over synthetic observations."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from sc2.data import Difficulty

from core.strategy_policy import strategy_macro
from driver.real_game_port import _resolve_difficulty
from flow.atoms import EvaluationContext
from flow.executor import FlowExecutor
from game.events import Intent
from planning.arbitration import trigger
from planning.campaign import recommend
from planning.recovery import board
from runtime.campaign_orders import invest
from runtime.macro import MacroConfig
from runtime.recovery import priorities, required_force, response
from tests.offline.test_campaign import confirm, observe, stop, threats
from tests.offline.test_command_posture import scene
from tests.offline.test_strategy_comparison import Trial
from tests.runtime.test_adaptive_battle import decide, runtime, soldier
from tests.support.repair_fixtures import CATALOG, building, state
from tools.dynamic_trial import DynamicTrial
from tools.llm_match import Match


def setback(s):
    s.variables["_battle"].update(
        required=32,
        setback=dict(
            id=1,
            start=127,
            total=8,
            missing=3,
            heavy=False,
            crossing=False,
            initial=32,
            previous_enemy=290,
            previous_power=140,
        ),
    )


def example(answer="M"):
    c, p, port, m = scene(answer)
    s = p.executor.strategies["main"]
    setback(s)
    observe(p, port, 130)
    return c, p, port, m, s


def ask(c, local=False):
    return c.post("/api/campaign/arbitrate", params={"recover": True, "use_model": not local}, json={}).json()


def test_level_six():
    assert _resolve_difficulty("harder", Difficulty) == Difficulty.Harder
    assert Difficulty.Harder.value == Difficulty.Hard.value + 1


@pytest.mark.parametrize(
    ("answer", "source", "mode"),
    [
        ("M", "model", "M"),
        ("R", "model", "R"),
        ("P", "invalid", "R"),
        ("M blah", "invalid", "R"),
        (RuntimeError(), "offline", "R"),
    ],
)
def test_receipt_and_cancel(answer, source, mode):
    c, p, port, m, s = example(answer)
    d = ask(c)
    assert d["arbitration"] == source and d["mode"] == mode
    assert not s.variables.get("_rebuild") and "上波8损失3" in m.queries[-1] and "优先科技实验室" not in m.queries[-1]
    order = confirm(c, d)["response"]
    assert order["mode"] == mode and order["local"] == "R"
    assert not confirm(c, d)["ok"] and not ask(c)["ok"]
    assert stop(c, order)["ok"] and not s.variables.get("_rebuild")
    assert not stop(c, order)["ok"]


def test_local_uses_no_model_and_wrong_session_denied():
    c, p, port, m, s = example()
    assert c.post("/api/campaign/arbitrate?recover=true", headers={"X-SC2-Session": "bad"}, json={}).status_code >= 400
    d = ask(c, True)
    assert d["mode"] == "R" and d["arbitration"] == "rules" and not m.queries


@pytest.mark.parametrize("reason", ["expired", "defense", "replaced", "revision"])
def test_revalidate_before_apply(reason):
    c, p, port, m, s = example()
    d = ask(c)
    if reason == "replaced":
        s.variables["_battle"]["setback"]["id"] = 2
    if reason == "revision":
        p.control.revision += 1
    observe(p, port, 170 if reason == "expired" else 133, more=threats("roach", 5, 16) if reason == "defense" else ())
    assert not confirm(c, d)["ok"] and "_rebuild" not in s.variables


def test_model_answer_cannot_revive_an_ended_wave():
    c, p, port, m, s = example()

    def delayed(_):
        s.variables["_battle"].pop("setback")
        observe(p, port, 143)
        return "M"

    m.complete = delayed
    assert ask(c)["status"] == "stale"


def test_recovery_gates_and_local_counterfactual():
    c, p, port, m, s = example()
    confirm(c, ask(c))
    w = state(t=168, buildings=[building(str(i), "terran/barracks") for i in range(4)])
    assert required_force(s, w, 32, 8, False) == 32
    assert required_force(s, w, 32, 8, False, shadow=True) == 17
    assert required_force(s, w, 32, 8, True, shadow=True) == 32
    assert required_force(s, w, 32, 25, False, shadow=True) == 25
    s.active_step_id = "attack"
    assert response(s, 168) is None and not s.variables.get("_rebuild")


def test_bad_crossing_progressive_floor_and_no_false_deaths():
    s = runtime()
    s.active_step_id = "attack"
    units = [soldier(str(i)) for i in range(20)]
    decide(s, 105, units)
    s.active_step_id = "retreat"
    assert decide(s, 108, units[:5], reserves=units[5:8])["_battle_required"] == 35
    assert s.variables["_battle"]["setback"]["missing"] == 12
    assert decide(s, 145, units[:5])["_battle_required"] == 33
    assert decide(s, 174, units[:5])["_battle_required"] == 26
    assert decide(s, 194, units[:5])["_battle_required"] == 21
    assert decide(s, 198, units[:5])["_battle_required"] == 20


def test_automatic_production_order_and_guard():
    c, p, port, m, s = example()
    confirm(c, ask(c))
    gs = state(t=133, minerals=480, buildings=[building(str(i), "terran/barracks") for i in range(2)])
    cfg = strategy_macro(MacroConfig(), "sustain_push", gs, s)
    assert cfg.recovery_mode == "M" and cfg.production_building_target >= 3
    rows = [Intent(kind="train", type_ref="terran/" + t) for t in ("scv", "marine", "marauder", "supply_depot")]
    assert priorities(rows, "P")[:2] == [rows[3], rows[2]]
    assert priorities(rows, "W")[:2] == [rows[3], rows[0]]
    assert priorities(rows, "R")[1] == rows[1]
    observe(p, port, 140, more=threats("roach", 5, 16))
    assert not s.variables.get("_rebuild")


def test_offered_and_priced_by_current_danger_and_economy():
    c, p, port, m, s = example()
    b = {**p.latest_state["campaign"], "counter": "HEAVY", "workers": 10, "marines": 10, "gas": 90}
    r = board(b, s.variables["_battle"], "regroup", None)
    assert r["rule"] == "W" and set(r["choices"]) == set("RMPW")
    b.update(workers=20)
    assert board(b, s.variables["_battle"], "regroup", None)["rule"] == "P"
    b.update(counter="AIR")
    assert "P" not in board(b, s.variables["_battle"], "regroup", None)["choices"]


@pytest.mark.parametrize("mode", ["campaign", "local"])
def test_trial_runs_only_once_per_setback(mode):
    class Relay(Trial):
        def post(self, path, **params):
            result = super().post(path, **params)
            self.calls = len(self.model.queries)
            return result

    t = Relay(mode, "M")
    t.trial = DynamicTrial()
    setback(t.p.executor.strategies["main"])
    t.tick(130)
    assert t.events[-1][0] == "recovery_decision"
    assert t.events[-1][1]["model_used"] == (mode == "campaign")
    assert t.events[-1][1]["differs"] == (mode == "campaign")
    t.tick(131)
    assert len(t.model.queries) == int(mode == "campaign")


@pytest.mark.parametrize("phase", ["attack", "retreat", "regroup"])
def test_home_contact_keeps_firing_even_against_superior_numbers(phase):
    s = runtime()
    s.active_step_id = phase
    front = [soldier(str(i)) for i in range(6)]
    enemies = [soldier("enemy" + str(i), owner=1, x=8 + i, dps=45) for i in range(8)]
    params = decide(s, 10, front, enemies)
    assert not params["_battle_withdraw"] and params["_battle_intercept"] == enemies[0].pos
    ctx = EvaluationContext(
        state(t=10, units=front + enemies), groups={"main": [u.unit_ref for u in front]}, params=params
    )
    frame = FlowExecutor().evaluate(s.ir, phase, ctx)
    assert frame.branch_id == "intercept" and [a["action"] for a in frame.actions] == ["attack_move_to"] * 2
    assert not decide(s, 11, front)["_battle_intercept"]


def test_regroup_can_lose_an_army_while_defending():
    s = runtime()
    troops = [soldier(str(i)) for i in range(20)]
    enemies = [soldier("e" + str(i), owner=1, x=8, dps=30) for i in range(6)]
    decide(s, 10, troops, enemies)
    decide(s, 11, troops, enemies)
    decide(s, 16, troops[:7], enemies, reserves=troops[7:])
    memory = s.variables["_battle"]
    assert "setback" not in memory
    decide(s, 19, troops[:7], enemies)
    assert memory["setback"]["missing"] == 13 and memory["setback"]["defense"]
    decide(s, 20, troops[:3], enemies)
    assert memory["failed_waves"] == 1 and memory["decision"]["required_wave"] == 3
    assert decide(s, 41, troops[:3])["_battle_required"] == 24


def test_under_siege_only_completed_labs_replace_marines():
    bar = building("b", "terran/barracks")
    bar = replace(bar, production={"addon_ref": "l"})
    lab = building("l", "terran/barracks_tech_lab")
    config = MacroConfig(campaign=dict(danger=True, counter="HEAVY", since=0, until=60), infantry_anti_armor=True)
    normal = [Intent(kind="train", unit_refs=("b",), type_ref="terran/marine")]
    w = state(t=10, buildings=[bar, lab], gas=25)
    commands = invest(w, CATALOG, config, normal)
    assert [(i.kind, i.type_ref) for i in commands] == [("train", "terran/marauder")]
    assert invest(w, CATALOG, replace(config, infantry_anti_armor=False), normal) == normal
    assert invest(state(t=10, buildings=[bar, lab], gas=24), CATALOG, config, normal) == normal
    assert invest(state(t=10, buildings=[bar]), CATALOG, config, normal) == normal


def test_current_frame_mode_returns_native_result_before_target_and_restores_client(monkeypatch):
    import sc2.main as sdk

    calls = []

    class Observe:
        _game_result = None

        async def observation(self, game_loop=None):
            calls.append(game_loop)
            if len(calls) == 3:
                self._game_result = {1: "Defeat"}
            return SimpleNamespace(observation=SimpleNamespace(observation=SimpleNamespace(game_loop=10)))

    monkeypatch.setattr(sdk, "Client", Observe)

    async def play():
        client = sdk.Client()
        await client.observation(10)
        game.poll_current = True
        result = await client.observation(14)
        assert result.observation.observation.game_loop == 10
        assert client._game_result == {1: "Defeat"}
        raise RuntimeError("port finished")

    game = SimpleNamespace(
        now=10 / 22.4, realtime=True, poll_current=False, port=SimpleNamespace(start=lambda: asyncio.run(play()))
    )
    with pytest.raises(RuntimeError, match="port finished"):
        Match.run_match(game)
    assert sdk.Client is Observe and calls == [10, None, None]


@pytest.mark.parametrize("use_model", [True, False])
def test_high_difficulty_opening_is_a_forecast_not_enemy_intel(use_model):
    c, p, port, model = scene("B")
    p.config.difficulty = "harder"
    b, _ = observe(p, port, 130)
    assert b["opening_risk"] and b["counter"] == "UNKNOWN" and not b["sightings"]
    assert trigger({**b, "now": 90}, {}) == "opening"
    assert trigger({**b, "now": 90, "opening_risk": False}, {}) is None
    assert recommend(b)[0] == "PIERCE"
    draft = c.post("/api/campaign/arbitrate", params={"use_model": use_model}, json={}).json()
    order = confirm(c, draft)["plan"]
    assert order["route"] == ("WEAPONS" if use_model else "PIERCE")
    assert order["economy"] == "EXPAND"
    if use_model:
        assert "约240秒可能" in model.queries[0] and "20步兵" in model.queries[0]
    else:
        assert not model.queries
    b, commands = observe(p, port, 133, army=11)
    assert not b["spare"] and not any(i.reason == "campaign_expand" for i in commands)
    s = p.executor.strategies["main"]
    assert s.active_step_id == "regroup" and s.variables["_battle"]["decision"]["required_wave"] >= 22
    b, commands = observe(p, port, 149, army=20)
    assert b["spare"] and any(i.reason == "campaign_expand" for i in commands)
    b, _ = observe(p, port, 280, army=7)
    assert not b["opening_risk"] and b["spare"]


def test_no_opening_prior_on_air_or_other_matchups():
    _, p, port, _ = scene()
    p.config.difficulty = "harder"
    b, _ = observe(p, port, 130, more=threats("mutalisk", 1))
    assert recommend(b)[0] != "PIERCE"
    p.config.opponent_race = "protoss"
    b, _ = observe(p, port, 145)
    assert not b["opening_risk"]


def test_changed_composition_returns_current_fallback_to_cockpit():
    c, p, port, model, s = example()

    def changed(_):
        observe(p, port, 135, more=threats("roach", 5), gas=60)
        return "M"

    model.complete = changed
    d = ask(c)
    assert d["suggested"] == "M" and d["arbitration"] == "change" and d["counter"] == "HEAVY"
    assert d["mode"] == d["live_rule"] == "P"
    assert confirm(c, d)["response"]["mode"] == "P"
