"""A/B parity, constrained choices, revalidation and income -> infantry tests."""

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from api import LiveProviders, create_app
from core.strategy_policy import strategy_macro
from planning.campaign import CODES, parse, prompt, recommend
from runtime.macro import MacroConfig, plan_macro
from tests.offline.test_campaign import ask, confirm, observe, stop, threats
from tests.offline.test_command_posture import scene
from tests.runtime.test_adaptive_battle import runtime
from tests.support.repair_fixtures import CATALOG, building, state, unit
from tools.campaign_trial import CampaignTrial


def local(c):
    return c.post("/api/campaign/local", json={}).json()


def test_rule_only_without_model_respects_session_and_user_approval():
    _, p, port, m = scene()
    c = TestClient(
        create_app(
            LiveProviders(
                live_state_provider=p.state_provider, runtime_command_handler=p.runtime_handler, flow_editor=p
            )
        ),
        base_url="http://127.0.0.1:8000",
    )
    assert c.post("/api/campaign/local", json={}).status_code >= 400
    c.headers["X-SC2-Session"] = p.control.session_id
    b, _ = observe(p, port, 131)
    before = list(port.submitted)
    d = local(c)
    assert d["status"] == "preview" and tuple([d["route"], d["economy"], d["evidence"]]) == recommend(b)
    assert not m.queries and port.submitted == before
    plan = confirm(c, d)["plan"]
    assert plan["route"] == "WEAPONS" and plan["economy"] == "EXPAND"
    assert not confirm(c, d)["ok"]
    _, orders = observe(p, port, 133)
    assert any(i.reason == "campaign_expand" for i in orders)
    assert stop(c, plan)["ok"]


@pytest.mark.parametrize("code", list(CODES))
def test_only_allowed_pairs_and_single_use_ticket(code):
    c, p, port, m = scene(code.lower() + "\n")
    b, _ = observe(p, port, 128)
    d = ask(c)
    assert p.control.session_id not in m.queries[0]
    assert (d["route"], d["economy"]) == CODES[code]
    assert d["evidence"] == "ECON"
    assert not parse("K", b)
    assert not parse(code + " and B", b)
    assert not parse(code * 2, b)
    assert not parse("F", {**b, "expandable": False})
    assert not parse("E", {**b, "counter": "AIR"})
    assert not parse("F", {**b, "counter": "AIR"})
    assert "先掠夺者" not in prompt({**b, "counter": "AIR"})
    assert confirm(c, d)["ok"]
    m.text = "K"
    assert ask(c)["status"] == "keep"


@pytest.mark.parametrize(("enemy", "route"), [("roach", "PIERCE"), ("zergling", "PLATING"), ("mutalisk", "WEAPONS")])
def test_both_sources_can_make_the_same_investment(enemy, route):
    c, p, port, m = scene()
    b, _ = observe(p, port, 131, more=threats(enemy, 5))
    d = local(c)
    assert not m.queries and d["route"] == route
    m.text = next(k for k, v in CODES.items() if v == (d["route"], d["economy"]))
    other = ask(c)
    assert all(other[k] == d[k] for k in ("route", "economy", "evidence", "generation"))
    assert not confirm(c, d)["ok"]
    b, _ = observe(p, port, 139, more=threats("roach", 6, 15))
    assert not b["available"] and not confirm(c, other)["ok"]


def test_rule_does_not_restart_upgrade_or_expand_when_recovering():
    c, p, port, _ = scene()
    b, _ = observe(p, port, 131)
    assert recommend({**b, "attack": 1})[0] == "PLATING"
    assert recommend({**b, "armor": 1})[0] == "WEAPONS"
    assert recommend({**b, "losses": 1, "minerals": 600})[1] == "HOLD"
    assert recommend({**b, "researching": True, "plan": {"route": "WEAPONS"}, "counter": "LIGHT"})[0] == "WEAPONS"
    assert not p.latest_state["campaign"]["plan"]


class Trial:
    def __init__(self, mode, reply):
        self.c, self.p, self.port, self.model = scene(reply)
        self.pipeline = self.p
        self.case = mode
        self.now = 0
        self.calls = 0
        self.events = []
        self.trial = CampaignTrial()

    def post(self, path, **params):
        self.calls += int(path == "campaign/preview")
        return self.c.post("/api/" + path, json=params).json()

    def log(self, kind, **values):
        self.events.append((kind, values))

    def tick(self, t, **args):
        self.now = t
        observe(self.p, self.port, t, **args)
        self.trial.tick(self, self.p.latest_state)


@pytest.mark.parametrize(
    ("mode", "answer", "status", "fallback", "different"),
    [
        ("local", RuntimeError(), "applied", None, False),
        ("campaign", "B", "applied", None, False),
        ("campaign", "D", "applied", None, True),
        ("campaign", "", "empty", "preview", False),
        ("campaign", "Z", "invalid", "preview", False),
    ],
)
def test_same_window_fallback_is_not_credited_to_model(mode, answer, status, fallback, different):
    trial = Trial(mode, answer)
    trial.tick(126)
    trial.tick(167)
    assert not trial.p.latest_state["campaign"]["plan"]
    trial.tick(168)
    kind, r = trial.events[-1]
    assert kind == "decision" and r["status"] == status and r["fallback"] == fallback
    assert r["differs"] is different and r["active"]["economy"] == "EXPAND"
    assert trial.calls == len(trial.model.queries) == (mode == "campaign")
    assert (r["selected"] is None) == bool(fallback)


def test_danger_after_sampling_blocks_both_fallback_and_confirmation():
    trial = Trial("campaign", "F")
    trial.tick(126)
    trial.tick(168, more=threats("roach", 5, 16))
    kind, r = trial.events[-1]
    assert kind == "decision" and not r["active"] and not r["fallback"] and r["status"] == "stale"


def economy(bars=6, bases=2, bank=1200, extra=(), used=90, units=()):
    world = state(
        t=400,
        minerals=bank,
        gas=0,
        cap=100,
        used=used,
        units=units,
        buildings=[
            *[building(str(i), "terran/barracks") for i in range(bars)],
            *[building("CC" + str(i), "terran/command_center") for i in range(bases)],
            *extra,
        ],
    )
    cfg = strategy_macro(MacroConfig(enabled=True), "sustain_push", world, runtime())
    return world, cfg


def test_dual_income_scales_production_and_recruits_past_old_limit():
    marines = [unit("m" + str(i)) for i in range(48)]
    world, cfg = economy(units=marines)
    assert cfg.production_building_target == 7 and cfg.army_target == 60 and cfg.supply_buffer >= 16
    assert len([i for i in plan_macro(world, CATALOG, cfg) if i.type_ref == "terran/marine"]) == 6
    assert economy(bases=1)[1].army_target == 48
    assert economy(bars=9)[1].army_target == 84
    assert economy(bars=9)[1].production_building_target == 9
    assert economy(bars=8, bank=65)[1].production_building_target == 8
    assert economy(extra=[building("foundation", "terran/barracks", progress=0.2)])[1].production_building_target == 7
    walker = unit("builder", "terran/scv", orders=({"ability": "TERRANBUILD_BARRACKS"},))
    assert economy(units=[walker])[1].production_building_target == 6
    assert not plan_macro(world, CATALOG, replace(cfg, enabled=False))


@pytest.mark.parametrize(("extra", "used", "expected"), [(0, 90, 1), (1, 94, 1), (1, 86, 0), (2, 98, 0)])
def test_depot_overlap_is_bounded_and_counts_supply_in_flight(extra, used, expected):
    gs, cfg = economy(
        used=used,
        units=[unit("builder", "terran/scv")],
        extra=[building("d" + str(i), "terran/supply_depot", progress=0.45) for i in range(extra)],
    )
    assert sum(i.type_ref == "terran/supply_depot" for i in plan_macro(gs, CATALOG, cfg)) == expected


def test_compatible_client_limits_short_system_prompt_to_strategic_choices():
    import json

    import httpx

    from agent.llm import OpenAICompatibleLLMClient
    from planning.campaign import CLASSIFIER

    calls = []

    def answer(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "B"}}]})

    llm = OpenAICompatibleLLMClient(api_key="test", max_tokens=1234, transport=httpx.MockTransport(answer))
    assert llm.complete_campaign("sample") == "B"
    llm.complete("normal")
    assert calls[0]["messages"] == [{"role": "system", "content": CLASSIFIER}, {"role": "user", "content": "sample"}]
    assert calls[1]["messages"] == [{"role": "user", "content": "normal"}]
    assert [c["max_tokens"] for c in calls] == [1234, 1234]


def test_backlog_uses_larger_cohort_only_with_active_field_coordination():
    from tests.runtime.test_reinforcement_rendezvous import FRONT, call, setup, tick

    s, g, w = setup(44)
    s.variables["_battle"]["decision"]["field"] = {"reinforce_min": 8}
    g.pool.lease("other", [g.pool.free["r0"]])
    s.variables["_field"] = {"scouts": {"r1": {}}}
    orders = call(s, g, w)
    sent = {r for i in orders for r in i.unit_refs}
    assert len(sent) == 32 and not {"r0", "r1"} & sent
    assert len(g.get("g").leased_units) == 8
    updated = tick(s, g, w, 63, pos=FRONT)
    call(s, g, updated)
    assert len(g.get("g").leased_units) == 50
    assert not {"r0", "r1"} & set(g.get("g").leased_units)
    assert set(g.get("g").leased_units) == set(s.variables["_battle"]["wave"])


def test_small_batches_unchanged_and_recruits_outside_radius_do_not_join():
    from game import Point2
    from tests.runtime.test_reinforcement_rendezvous import call, setup, tick

    s, g, w = setup(21)
    s.variables["_battle"]["decision"]["field"] = {"reinforce_min": 8}
    orders = call(s, g, w)
    assert sum(len(i.unit_refs) for i in orders) == 16
    call(s, g, tick(s, g, w, 63, pos=Point2(120, 120)))
    assert len(g.get("g").leased_units) == 8


def test_extra_parallel_barracks_requires_funded_expansion_and_room():
    foundation = building("unfinished", "terran/barracks", progress=0.2)
    gs, _ = economy(extra=[foundation])
    s = runtime()
    s.status = "RUNNING"
    s.variables["_campaign"] = dict(since=230, until=490, danger=False, economy="EXPAND", bases=2)
    cfg = MacroConfig(enabled=True)
    assert strategy_macro(cfg, "sustain_push", gs, s).production_building_target == 8
    two, _ = economy(extra=[foundation, replace(foundation, building_ref="another")])
    assert strategy_macro(cfg, "sustain_push", two, s).production_building_target == 8
    scarce, _ = economy(bank=600, extra=[foundation])
    assert strategy_macro(cfg, "sustain_push", scarce, s).production_building_target == 7
    s.variables["_campaign"]["danger"] = True
    assert strategy_macro(cfg, "sustain_push", gs, s).production_building_target == 7
