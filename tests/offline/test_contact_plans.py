"""Contact forecasts, controllable arms and confirmation boundaries."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from driver.sc2_mapping import _combat_profile
from game.combat import CombatProfile
from game.events import Intent
from planning.contingency import branch
from runtime.engagement import estimate, forecast, opponents
from runtime.fire_control import assignments, coordinate, position
from tests.offline.test_campaign import confirm, observe, stop, threats
from tests.offline.test_command_posture import scene
from tests.runtime.test_adaptive_battle import runtime, soldier
from tests.support.repair_fixtures import state
from tools.dynamic_trial import DynamicTrial


def line(n=8, x=12, timer=0):
    return [
        replace(soldier(str(i), x=x, y=10 + i % 3), combat=CombatProfile(10, 5, 10, 5, cooldown_loops=timer))
        for i in range(n)
    ]


def attackers(n=3, x=16):
    return [soldier("e" + str(i), owner=1, x=x, y=10 + i % 3) for i in range(n)]


def grid():
    return dict(pathing=[[1] * 40 for _ in range(40)], pathing_step=1)


def test_timing_is_observed_only_for_allies():
    u = SimpleNamespace(ground_range=5, ground_dps=10, air_range=0, air_dps=0, is_mine=True, weapon_cooldown=9)
    assert _combat_profile(u).cooldown_loops == 9
    u.is_mine = False
    assert _combat_profile(u).cooldown_loops is None
    with pytest.raises(ValueError):
        CombatProfile(1, 1, 0, 0, cooldown_loops=-5)


def test_cohort_and_threat_persistence():
    front, enemy = line(5), attackers(12)
    assert estimate(front, []) is None
    assert estimate(line(12), attackers(2))["outlook"] == "edge"
    memory = {}
    for t in [1, 1.2, 1.7]:
        sample, withdraw = forecast(memory, state(t=t, units=front + enemy), front, front[0].pos, False)
        assert sample["outlook"] == "risk" and withdraw == (t == 1.7)
    assert not forecast(memory, state(t=2, units=front + enemy), front, front[0].pos, True)[1]
    forecast(memory, state(t=7.1, units=front[:4]), front[:2], front[0].pos, False)
    assert memory["last_fight"]["lost"] == 1 and memory["last_fight"]["actual"] == 0.2


def test_ranged_approach_and_reload_change_forecast():
    a = estimate(line(), attackers())
    assert a["own_loss"] > estimate(line(), attackers(x=27))["own_loss"]
    assert a["firing"] == 8
    assert estimate(line(4, timer=84), attackers(10))["enemy_loss"] < estimate(line(4), attackers(10))["enemy_loss"]


def test_volley_cap_and_no_air_chase():
    front = line()
    targets = attackers()
    targets[1] = replace(targets[1], hp=5)
    assignments_now = assignments("F", front, targets, {}, state(t=10), False, False, {})
    assert list(assignments_now.values()).count(("focus_fire", "e1")) == 1
    assert not assignments("F", front, attackers(x=35), {}, state(t=10), False, False, {})
    ground = [
        replace(u, combat=CombatProfile(15, 6, 0, 0, cooldown_loops=0), type_ref="terran/marauder") for u in front
    ]
    air = [replace(u, combat=CombatProfile(15, 6, 0, 0, flying=True)) for u in targets]
    assert not assignments("F", ground, air, {}, state(t=10), False, False, {})


def test_kite_only_on_reload_with_support_and_valid_terrain():
    front = line(9, timer=10)
    enemy = attackers()
    w = state(t=90)
    kites = assignments("K", front, enemy, grid(), w, False, False, {})
    assert 0 < len(kites) <= 3 and all(k == "move" and p.x < 12 for k, p in kites.values())
    assert not assignments("F", front, enemy, grid(), w, False, False, {})
    assert not assignments("K", front, enemy, {}, w, False, False, {})
    assert not position(front[0], enemy[0], front[:1], enemy, grid(), w, 2)
    assert not assignments("K", front, enemy, grid(), w, False, False, {u.unit_ref: 89.8 for u in front})
    assert all(k == "focus_fire" for k, _ in assignments("K", line(), enemy, grid(), w, False, True, {}).values())


def test_line_reforms_outside_range_but_defense_wont_back_off():
    front = line(6)
    assert any(
        k == "screen"
        for k, _ in assignments("L", front, attackers(x=20), grid(), state(t=10), True, False, {}).values()
    )
    assert not assignments("L", front, attackers(x=20), grid(), state(t=10), True, True, {})


def test_coordination_honours_manual_control_diversion_and_retreat():
    s = runtime()
    front = line()
    enemies = attackers()
    s.active_step_id = "attack"
    s.variables.update(
        _battle=dict(goal_kind="attack", decision={"time": 10, "exchange": estimate(front, enemies)}),
        _field={"diverted": ["3"]},
    )
    p = SimpleNamespace(
        config=SimpleNamespace(strategy_instance_id="main"),
        executor=SimpleNamespace(strategies={"main": s}),
        groups=SimpleNamespace(groups={"g": True}, get=lambda gid: SimpleNamespace(status="active")),
        port=None,
        pool=SimpleNamespace(user_leased={"0": True}, group_units=lambda gid: front),
    )
    first = Intent(kind="attack", unit_refs=("1", "2", "4", "5"), reason="flow", target=enemies[0].pos)
    other = Intent(kind="move", unit_refs=("2",), reason="scout", target=enemies[0].pos)
    w = state(t=10, units=front + enemies)
    orders = coordinate(p, w, [first, other])
    fire = [r for i in orders if i.kind == "focus_fire" for r in i.unit_refs]
    assert fire and not {"0", "2", "3"}.intersection(fire)
    assert other in orders and not set(fire).intersection(r for i in orders if i.reason == "flow" for r in i.unit_refs)
    s.active_step_id = "retreat"
    assert coordinate(p, w, [other]) == [other]


def ask(c, local=False):
    return c.post("/api/campaign/arbitrate", params={"prepare": True, "use_model": not local}, json={}).json()


@pytest.mark.parametrize(
    "answer,source",
    [("L", "model"), ("F", "model"), ("K", "model"), ("ignore", "invalid"), (RuntimeError(), "offline")],
)
def test_live_preview_revalidate_cancel_and_replay(answer, source):
    c, p, port, model = scene(answer)
    b, _ = observe(p, port, 145)
    before = list(port.submitted)
    preview = ask(c)
    assert not b["contingency"] and list(port.submitted) == before
    assert preview["arbitration"] == source
    assert "条件预案" in model.queries[-1]
    active = confirm(c, preview)["contingency"]
    assert active["mode"] == (answer if source == "model" else active["local"])
    assert not confirm(c, preview)["ok"]
    assert stop(c, active)["ok"] and not stop(c, active)["ok"]


@pytest.mark.parametrize("cause", ["time", "revision", "home", "composition"])
def test_invalidation(cause):
    c, p, port, model = scene("F")
    observe(p, port, 145)
    draft = ask(c, True)
    assert not model.queries
    if cause == "revision":
        p.control.revision += 1
    more = threats("roach", 5, 17 if cause == "home" else 90) if cause in ("composition", "home") else ()
    observe(p, port, 190 if cause == "time" else 146, more=more)
    assert not confirm(c, draft)["ok"]


def test_compare_keeps_economy_and_recovery_local():
    from tests.offline.test_setback_response import setback
    from tests.offline.test_strategy_comparison import Trial

    class Relay(Trial):
        def post(self, path, **params):
            result = super().post(path, **params)
            self.calls = len(self.model.queries)
            return result

    for mode in ("campaign", "local"):
        t = Relay(mode, "K")
        t.trial = DynamicTrial(tactics=True)
        t.tick(130)
        assert not t.model.queries
        t.tick(150)
        assert t.events[-1][0] == "plan_decision"
        assert bool(t.events[-1][1]["model_used"]) == (mode == "campaign")
        setback(t.p.executor.strategies["main"])
        t.tick(151)
        assert t.events[-1][0] == "recovery_decision" and not t.events[-1][1]["model_used"]
        assert len(t.model.queries) == int(mode == "campaign")


def test_blind_first_contact_is_not_clearance():
    front = line(41)
    enemies = attackers(3)
    w = state(t=780, units=front + enemies)
    memory = {}
    sample, _ = forecast(memory, w, front, front[0].pos, False)
    assert sample["own_loss"] < 0.2 and sample["outlook"] == "uncertain" and sample["uncertain"]
    assert branch("L", sample) == "L"
    assert branch("L", {**sample, "uncertain": False, "outlook": "edge"}) == "F"
    assert branch("K", {**sample, "melee": 2}) == "K"
    forecast(memory, state(t=786, units=front[:20] + enemies), front[:20], front[0].pos, False)
    assert memory["last_fight"]["uncertain"] and memory["last_fight"]["lost"] == 21


def test_baneling_without_weapon_still_threatens_and_takes_priority():
    front = line(6)
    enemies = attackers(2)
    baneling = replace(enemies[0], type_ref="zerg/baneling", combat=CombatProfile(0, 0, 0, 0))
    w = state(t=500, units=front + [baneling, enemies[1]])
    hostile = opponents(w, front[0].pos)
    assert len(hostile) == 2
    sample = estimate(front, hostile)
    assert sample["explosive"] == 1 and sample["own_loss"] > estimate(front, hostile[1:])["own_loss"]
    assert branch("L", sample) == "K" and branch("F", sample) == "F"
    assert assignments("F", front, hostile, grid(), w, False, False, {})["0"] == ("focus_fire", baneling.unit_ref)
    assert opponents(state(t=501, units=front), front[0].pos) == []


def test_visible_special_threat_does_not_invent_weapon_damage():
    front = line()
    caster = replace(attackers(1)[0], type_ref="zerg/infestor", combat=CombatProfile(0, 0, 0, 0))
    w = state(t=300, units=front + [caster])
    sample, _ = forecast({}, w, front, front[0].pos, False)
    assert sample["uncertain"] and sample["casters"] == 1 and sample["own_loss"] == 0


def test_detected_burrowed_lurker_is_uncertain_only_while_visible():
    front = line(4)
    lurker = replace(attackers(1)[0], type_ref="unknown/lurkermpburrowed", combat=CombatProfile(18, 9, 0, 0))
    memory = {}
    sample, _ = forecast(memory, state(t=1, units=front + [lurker]), front, front[0].pos, False)
    assert sample["uncertain"] and sample["casters"] == 1 and sample["own_loss"] > 0
    assert forecast(memory, state(t=2, units=front), front, front[0].pos, False) == (None, False)


def test_tactical_sightings_outside_macro_counters_reach_model_and_expire():
    c, p, port, model = scene("L")
    enemies = [replace(threats(name, 1)[0], unit_ref=name) for name in ("infestor", "ravager", "viper")]
    burrowed = replace(threats("lurker", 1)[0], type_ref="unknown/lurkermpburrowed")
    b, _ = observe(p, port, 145, more=enemies + [burrowed])
    assert b["counter"] == "UNKNOWN" and not b["sightings"]
    ask(c)
    assert b["species"] == ["infestor", "lurker_burrowed", "ravager", "viper"]
    assert all(name in model.queries[-1] for name in b["species"])
    assert observe(p, port, 215)[0]["species"] == b["species"]
    assert not observe(p, port, 221)[0]["species"]
