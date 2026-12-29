"""Late investment, safe staging and endgame search share the production paths."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import Point2
from planning.arbitration import resolve, trigger
from planning.campaign import UPGRADES
from planning.horizon import investment_prompt, skip_reason
from runtime.objective_director import direct_attack
from runtime.withdrawal import ready_to_regroup
from tests.offline.test_campaign import confirm, natural, observe
from tests.offline.test_command_posture import scene
from tests.offline.test_dynamic_strategy import review
from tests.offline.test_strategy_comparison import Trial
from tests.runtime.test_adaptive_battle import decide, soldier
from tests.runtime.test_cleanup import wave
from tests.runtime.test_field_ops import FOG, dispatch
from tests.runtime.test_reinforcement_rendezvous import FRONT, HOME, call, setup, tick
from tools.dynamic_trial import DynamicTrial


def test_stage_excludes_taken_reserved_and_unrelated_units():
    s, g, w = setup(24)
    s.active_step_id = "retreat"
    s.variables["_battle"]["decision"]["ramp"] = list(HOME)
    s.variables["_field"] = {"scouts": {"r1": {}}}
    g.pool.user_takeover("r0")
    s.variables["_reinforcement_retry"] = {"r2": 90}
    orders = call(s, g, w)
    assert len(orders) == 1 and orders[0].reason == "reinforce_stage"
    assert len(orders[0].unit_refs) == 21 and orders[0].target == HOME
    assert not call(s, g, tick(s, g, w, 61))
    assert len(g.get("g").leased_units) == 8 and not s.variables["_assembly"]["near"]
    g.pool.user_takeover("r3")
    s.status = "STOPPED"
    stop = call(s, g, w)
    assert all(i.kind == "stop" and "r3" not in i.unit_refs for i in stop)
    assert "_assembly" not in s.variables


def test_only_physical_and_stable_replacements_may_prepare_early():
    s, g, w = setup(22)
    s.active_step_id = "retreat"
    s.variables["_battle"]["decision"]["ramp"] = list(HOME)
    w = tick(s, g, w, 62, pos=HOME)
    assert not call(s, g, w)
    front = list(w.units[:8])
    assert not ready_to_regroup(s, w, HOME, front, 12, False)
    w = tick(s, g, w, 65)
    call(s, g, w)
    assert ready_to_regroup(s, w, HOME, front, 12, False)
    assert not ready_to_regroup(s, w, HOME, front, 25, False)
    assert not ready_to_regroup(s, w, HOME, front, 12, True)
    assert not ready_to_regroup(s, tick(s, g, w, 67), HOME, front, 12, False)
    decision = decide(s, 65.2, front, reserves=w.units[8:])
    assert decision["_battle_reform"] and not decision["_battle_rallied"]
    assert s.variables["_battle"]["early_regroups"] == 1
    s.active_step_id = "regroup"
    assert not decide(s, 66, front, reserves=w.units[8:])["_battle_rallied"]


@pytest.mark.parametrize("case", ["stale", "threat", "defend", "unsafe_ramp"])
def test_unsafe_or_stale_withdrawal_does_not_draw_away_reserves(case):
    s, g, w = setup(18)
    s.active_step_id = "retreat"
    d = s.variables["_battle"]["decision"]
    d["ramp"] = list(FRONT if case == "unsafe_ramp" else HOME)
    if case == "stale":
        d["time"] -= 1
    if case == "threat":
        w = replace(w, units=(*w.units, soldier("threat", owner=1)))
    if case == "defend":
        s.variables["_battle"].update(goal_kind="defend", goal=list(HOME))
    assert not call(s, g, w) and "_assembly" not in s.variables


def test_surplus_must_be_sustained_and_safe():
    c, p, port, m = scene("A")
    b, _ = observe(p, port, 130, army=11)
    assert b["spare"] and b["surplus_seconds"] == 0
    assert review(c)["economy"] == "HOLD"
    b, _ = observe(p, port, 148, army=11)
    assert b["surplus_seconds"] == 18
    preview = review(c)
    assert preview["arbitration"] == "surplus" and preview["economy"] == "EXPAND"
    assert "开矿已18秒" in m.queries[-1] and "400矿" in m.queries[-1]
    observe(p, port, 149, army=11, minerals=300)
    b, _ = observe(p, port, 150, army=11)
    assert b["surplus_seconds"] == 0
    assert resolve({**b, "surplus_seconds": 50, "pressure": True}, ("WEAPONS", "HOLD", "ECON"), "model")[1] == "model"


def test_short_window_avoids_new_natural_but_preserves_existing_mining():
    _, p, port, _ = scene()
    b, _ = observe(p, port, 150)
    b.update(remaining=164)
    assert skip_reason(b) == "late"
    assert resolve(b, ("WEAPONS", "EXPAND", "ECON"), "model")[1] == "late"
    assert resolve({**b, "second": True}, ("WEAPONS", "EXPAND", "ECON"), "model")[0][1] == "EXPAND"
    assert "剩164秒" in investment_prompt(b)
    assert trigger({**b, "now": 251, "plan": {"economy": "EXPAND"}}, b) == "deadline"


def test_avoid_model_on_known_upgrade_and_keep_choice_trace():
    t = Trial("campaign", "D")
    t.trial = DynamicTrial()
    t.tick(126)
    assert len(t.model.queries) == 1
    t.tick(210, upgrades=(UPGRADES["PLATING"],))
    assert len(t.model.queries) == 1
    assert t.events[-2][1]["skip_model"] == "upgrade_local"
    assert t.events[-1][1]["selected"] == ["WEAPONS", "EXPAND"]
    assert t.events[-1][1]["n"] is None


def test_model_unneeded_in_pressure_or_mature_state():
    c, p, port, m = scene("A")
    b, _ = observe(p, port, 130)
    assert skip_reason({**b, "pressure": True}) == "recover_local"
    assert skip_reason(b, "loss") == "recover_local"
    assert skip_reason(b, "opening") is None
    assert "降逾两成" in investment_prompt({**b, "rate": 630, "declining": True})
    b, _ = observe(p, port, 185, extra=[natural()], upgrades=(UPGRADES["PLATING"],))
    assert skip_reason(b, "contact") == "settled"


def test_live_deadline_blocks_spending_even_between_reviews():
    c, p, port, m = scene("B")
    p.config.game_seconds = 400
    observe(p, port, 200, minerals=350)
    assert confirm(c, review(c))["ok"]
    _, orders = observe(p, port, 245, minerals=850, army=12)
    assert not any(i.reason == "campaign_expand" for i in orders)
    assert review(c)["source"] == "late" and len(m.queries) == 1


def test_two_small_searches_have_separate_members_and_locations():
    s, g, w = wave(32)
    w = replace(w, buildings=(), map_layers={"visibility": FOG})
    targets = (Point2(113, 140), Point2(140, 113))
    tactical = SimpleNamespace(region_center=lambda _: FRONT, resource_search_points=targets, search_points=targets)
    actions = [i for i in dispatch(s, g, w, 420, tactical=tactical) if i.reason == "field_sweep"]
    assert {i.target for i in actions} == set(targets)
    assert sum(len(i.unit_refs) for i in actions) == len({r for i in actions for r in i.unit_refs}) == 8
    assert s.variables["_field"]["split_searches"] == 1


@pytest.mark.parametrize(("size", "visible", "should_move"), [(20, 2, True), (19, 2, False), (20, 0, False)])
def test_fast_search_does_not_claim_fog_or_spend_a_weak_wave(size, visible, should_move):
    s, g, w = wave(size)
    target = Point2(115, 115)
    t = SimpleNamespace(region_center=lambda _: FRONT, resource_search_points=(target,), search_points=(target,))
    w = replace(w, buildings=(), map_layers={"visibility": replace(FOG, default=visible)})
    memory = {}
    for now in (400, 410):
        scene = replace(w, game_time=now)
        info = {}
        from unittest.mock import patch

        with patch("runtime.objective_director.economic_search", return_value=target):
            goal = direct_attack(memory, scene, t, list(w.units), FRONT, HOME, FRONT, info, lambda p: 0, 500, True)
    assert (goal == target) == should_move
    assert not info.get("objective_visible_empty")
