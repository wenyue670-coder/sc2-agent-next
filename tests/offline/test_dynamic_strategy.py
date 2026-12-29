"""Round 11. Review, approval and actual assembly use the same rules in both arms."""

from dataclasses import replace

import pytest

from planning.arbitration import needs_model, resolve, trigger
from planning.campaign import UPGRADES
from runtime.reinforcements import columns
from tests.offline.test_campaign import confirm, natural, observe, threats
from tests.offline.test_command_posture import scene
from tests.offline.test_strategy_comparison import Trial
from tests.runtime.test_adaptive_battle import decide, runtime, soldier
from tests.runtime.test_reinforcement_rendezvous import FRONT, HOME, call, setup, tick
from tools.dynamic_trial import DynamicTrial


def review(c, local=False):
    return c.post("/api/campaign/arbitrate", params=dict(use_model=not local), json={}).json()


@pytest.mark.parametrize(
    ("answer", "source", "route"),
    [
        ("F", "model", "PIERCE"),
        ("", "empty", "WEAPONS"),
        ("Z", "invalid", "WEAPONS"),
        (RuntimeError(), "offline", "WEAPONS"),
    ],
)
def test_confirmation_required_and_single_use(answer, source, route):
    c, p, port, m = scene(answer)
    observe(p, port, 130)
    assert c.post("/api/campaign/arbitrate", headers={"X-SC2-Session": "wrong"}, json={}).status_code >= 400
    d = review(c)
    assert d["source"] == source and d["route"] == route
    assert d["live_rule"] == ["WEAPONS", "EXPAND"]
    assert len(m.queries) == 1 and "主力附近" in m.queries[0]
    assert not p.latest_state["campaign"]["plan"]
    plan = confirm(c, d)["plan"]
    assert not confirm(c, d)["ok"]
    m.text = "K"
    assert review(c)["status"] == "keep"
    assert plan == p.latest_state["campaign"]["plan"]


@pytest.mark.parametrize("local", [True, False])
def test_no_call_in_control_or_after_upgrades_without_investment(local):
    c, p, port, m = scene("F")
    if local:
        observe(p, port, 130)
    else:
        observe(p, port, 130, upgrades=tuple(set(UPGRADES.values())), extra=[natural()])
    d = review(c, local)
    assert d["source"] == ("rules" if local else "complete")
    assert not m.queries


@pytest.mark.parametrize("danger", [True, False])
def test_changing_board_while_model_busy(danger):
    c, p, port, m = scene("D")
    observe(p, port, 130)

    def delayed(_):
        observe(p, port, 191, more=threats("roach", 5, 16) if danger else ())
        return "D"

    m.complete = delayed
    d = review(c)
    if danger:
        assert d["status"] == "stale" and not d.get("ticket")
    else:
        assert d["at"] == 191 and d["source"] == "change"
        assert confirm(c, d)["plan"]["route"] == "WEAPONS"


def test_pressure_and_completed_tech_corrections_are_idempotent():
    _, p, port, _ = scene()
    observe(p, port, 130)
    b = {**p.latest_state["campaign"], "pressure": True, "attack": 1, "minerals": 450}
    choice, why = resolve(b, ("WEAPONS", "EXPAND", "ECON"), "model")
    assert choice == ("PLATING", "HOLD", "ECON") and why == "upgrade"
    assert resolve(b, choice, "model")[0] == choice
    assert resolve({**b, "second": True}, choice, "model")[1] == "workers"
    assert not needs_model({**b, "second": True, "armor": 1})
    b.update(plan=dict(route="WEAPONS", since=119), researching=True)
    assert resolve(b, choice, "model")[1] == "commit"


def test_review_events_and_cooldown():
    _, p, port, _ = scene()
    observe(p, port, 130)
    b = {**p.latest_state["campaign"], "spare": False, "plan": {"economy": "HOLD"}}
    assert trigger(b, {}) == "opening"
    assert not trigger({**b, "now": 184, "pressure": True}, b)
    for k, v, why in (
        ("plan", None, "renew"),
        ("pressure", True, "pressure"),
        ("losses", 4, "loss"),
        ("counter", "HEAVY", "contact"),
        ("armor", 1, "upgrade"),
        ("spare", True, "expansion"),
    ):
        assert trigger({**b, "now": 186, k: v}, b) == why
    assert trigger({**b, "now": 265}, b) == "interval"
    assert not trigger({**b, "now": 265, "available": False}, b)


@pytest.mark.parametrize("mode", ["local", "campaign"])
def test_dynamic_trial_actual_model_usage_and_budget(mode):
    class Dynamic(Trial):
        def post(self, path, **params):
            result = super().post(path, **params)
            self.calls = len(self.model.queries)
            return result

    t = Dynamic(mode, "D")
    t.trial = DynamicTrial()
    t.tick(126)
    kind, d = t.events[-1]
    assert kind == "decision" and d["status"] == "applied"
    assert d["model_used"] == d["differs"] == (mode == "campaign")
    t.calls = 5
    t.tick(270)
    assert not t.events[-1][1]["model_used"]


def test_distant_halves_do_not_fake_a_formed_wave():
    s = runtime()
    front = [soldier(str(i), x=25 if i % 2 else -25) for i in range(12)]
    assert not decide(s, 60, front)["_battle_rallied"]
    front[:9] = [soldier(str(i)) for i in range(9)]
    assert decide(s, 62, front)["_battle_rallied"]


def test_two_columns_recall_and_takeover():
    s, g, w = setup(31)
    s.variables["_battle"]["decision"]["field"] = {"reinforce_min": 8}
    call(s, g, w)
    assert len(columns(s)) == 1
    call(s, g, tick(s, g, w, 77))
    assert len(columns(s)) == 1
    call(s, g, tick(s, g, w, 78))
    a, b = columns(s)
    assert not set(a["refs"]) & set(b["refs"]) and len(g.get("g").leased_units) == 8
    a.update(mode="home", target=list(HOME))
    taken = b["refs"][0]
    g.pool.user_takeover(taken)
    call(s, g, tick(s, g, w, 84, pos=FRONT))
    assert len(columns(s)) == 1 and s.variables["_arrivals"] == 14
    assert taken not in g.get("g").leased_units
    s.status = "STOPPED"
    assert all(i.kind == "stop" for i in call(s, g, w))
    assert not columns(s)


def test_guard_uses_only_idle_free_units_near_a_real_threat():
    s, g, w = setup(12)
    s.variables["_battle"].update(goal_kind="defend", goal=[0, 0])
    s.variables["_field"] = {"scouts": {"r1": {}}}
    g.pool.user_takeover("r0")
    assert not call(s, g, w)
    w = replace(w, units=(*w.units, soldier("enemy", owner=1, x=8)))
    orders = call(s, g, w)
    assert len(orders) == 1 and orders[0].target == HOME and orders[0].reason == "reinforce_guard"
    assert set(orders[0].unit_refs) == {f"r{i}" for i in range(2, 12)}
    assert not call(s, g, tick(s, g, w, 63))
    s.variables["_battle"]["goal"] = [8, 0]
    assert not call(s, g, tick(s, g, w, 68))
    assert not columns(s)
