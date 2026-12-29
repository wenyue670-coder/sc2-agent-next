"""No map, race, seed or live model required for deployment regressions."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from driver.effects import hazards as read_hazards
from game import GameState, MapLayer, Point2, RawGameState
from game.combat import CombatProfile
from planning.contingency import rejection
from runtime.deployment import deploy
from runtime.engagement import estimate, opponents
from runtime.support import escort
from runtime.threats import hazards, warning
from tests.offline.test_combined_arms import field
from tests.offline.test_contact_plans import attackers, grid, line
from tests.support.repair_fixtures import state
from tools.contact_trial import PlanTrial


def enemy(name="protoss/colossus", x=24):
    return replace(attackers(1, x)[0], type_ref=name, combat=CombatProfile(12, 7, 0, 0))


@pytest.mark.parametrize(
    "name",
    [
        "protoss/colossus",
        "protoss/disruptor",
        "protoss/high_templar",
        "zerg/ravager",
        "unknown/siegetanksieged",
        "unknown/lurkermpburrowed",
    ],
)
def test_range_and_blast_not_confused_with_hidden_units(name):
    foe = enemy(name)
    w = state(t=100, units=[foe])
    a = estimate(line(), opponents(w, Point2(12, 10)))
    assert a["ranged"] == a["splash"] == 1
    assert not opponents(
        replace(w, map_layers={"visibility": MapLayer("visibility", 40, 40, default=1)}), Point2(12, 10)
    )


def test_spacing_changes_exposure_without_inventing_spell_damage():
    foe = enemy(x=16)
    tight = line(9)
    loose = [replace(u, pos=Point2(12, 10 + i * 3)) for i, u in enumerate(tight)]
    assert estimate(tight, [foe])["own_loss"] > estimate(loose, [foe])["own_loss"]
    caster = replace(foe, combat=CombatProfile(0, 0, 0, 0), type_ref="protoss/disruptor")
    assert estimate(tight, [caster])["own_loss"] == 0


def test_precursor_arms_only_forward_section_and_releases():
    p, w, s = field()
    t = p.pool.free["tank"]
    behind = replace(t, pos=Point2(8, 10), unit_ref="other")
    paired = [t, behind]
    e = enemy()
    mem = {}
    assert warning(mem, 100, t, [e], Point2(12, 10), paired)
    assert not warning(mem, 100, behind, [e], Point2(12, 10), paired)
    assert not warning(mem, 105, t, [e], Point2(12, 10), paired)
    assert not warning(mem, 113, t, [], Point2(12, 10), paired)
    w = replace(w, units=tuple(u for u in w.units if u.owner == 0) + (e,))
    assert [i.unit_refs for i in escort(p, w, s, []) if i.reason == "escort_predeploy"] == [("tank",)]
    s.variables.pop("_support")
    s.active_step_id = "retreat"
    assert not any(i.reason == "escort_predeploy" for i in escort(p, w, s, []))


@pytest.mark.parametrize("at_home,has_tank,expect", [(False, True, True), (True, True, False), (False, False, False)])
def test_vanguard_wait_is_finite(at_home, has_tank, expect):
    p, w, s = field()
    front = line(12)
    troop = front + [enemy("protoss/stalker"), p.pool.free["tank"]]
    w = state(t=100, units=troop)
    a = {"free_tanks": ["tank"] if has_tank else []}
    memo = {}
    orders = deploy(w, front, a, grid(), memo, at_home)
    assert bool(orders) == expect
    assert len(orders) <= 4 and all(k == "stage" for k, _ in orders.values())
    assert not deploy(replace(w, game_time=105), front, a, grid(), memo, at_home)


def test_spread_out_of_splash_without_replacing_all_guns():
    front = line(12)
    w = state(t=20, units=front + [enemy()])
    orders = deploy(w, front, {}, grid(), {}, False)
    assert 0 < len(orders) <= 4 and all(k == "spread" for k, _ in orders.values())
    assert len({(p.x, p.y) for _, p in orders.values()}) > 1
    assert not deploy(w, front, {}, {}, {}, False)


@pytest.mark.parametrize(
    "name", ["PSISTORMPERSISTENT", "RAVAGERCORROSIVEBILECP", "LURKERMP", "LIBERATORTARGETMORPHPERSISTENT"]
)
def test_effect_to_orders_and_no_persistent_phantom(name):
    point = Point2(12, 11)
    effect = SimpleNamespace(id=SimpleNamespace(name=name), positions=[point, point], is_mine=False)
    harmless = SimpleNamespace(id="SCANNERSWEEP", positions=[point])
    zones = read_hazards(SimpleNamespace(state=SimpleNamespace(effects=[effect, harmless])))
    assert len(zones) == 1
    raw = RawGameState(1, 100, 1, {}, tuple(line()), (), {}, hazards=zones)
    w = GameState.from_raw(raw)
    orders = deploy(w, list(w.units), {}, grid(), {}, True)
    assert orders and all(k == "dodge" and p.distance(point) > 1 for k, p in orders.values())
    assert not deploy(w, list(w.units), {}, dict(pathing=[[0] * 40 for _ in range(40)], pathing_step=1), {}, True)
    assert not hazards(replace(w, hazards=()))


def test_nova_is_a_zone_and_not_a_focus_target():
    orb = enemy("unknown/disruptorphased", 12)
    w = state(t=14, units=line() + [orb])
    assert hazards(w)[0][0] == "nova" and not opponents(w, orb.pos)
    orders = deploy(w, line(), {}, grid(), {}, False)
    assert orders and all(k == "dodge" for k, _ in orders.values())


def board():
    return dict(
        now=210,
        counter="LIGHT",
        generation=3,
        available=True,
        identity=1,
        species=["zergling"],
        arsenal={"rule": "M", "detection": False},
        sightings={"LIGHT": {"count": 10, "age": 0}},
    )


def test_request_after_confirmation_not_at_expiry_or_under_fire():
    trial = PlanTrial()
    b = board()
    assert not trial.ready(dict(b, species=[]))
    assert not trial.ready(b)
    assert trial.ready(dict(b, now=213))
    assert not trial.ready(dict(b, now=213, exchange={"attackers": 4}))
    assert not trial.ready(dict(b, now=214, plan={"until": 240}))
    assert not trial.ready(dict(b, now=216, sightings={"LIGHT": {"age": 59}}))
    assert not trial.ready(dict(b, now=216, available=False))
    assert not trial.ready(dict(b, now=217))
    assert trial.ready(dict(b, now=220))


@pytest.mark.parametrize(
    "update,reason",
    [
        ({"now": 251}, "expired"),
        ({"generation": 4}, "generation"),
        ({"species": []}, "lost_intel"),
        ({"arsenal": {"detection": True}}, "detection"),
        ({"available": False}, "unsafe"),
        ({"counter": "HEAVY"}, "enemy_change"),
    ],
)
def test_informed_receipt_keeps_all_guards(update, reason):
    draft = dict(
        at=210,
        counter="LIGHT",
        identity=1,
        generation=3,
        session_id="s",
        revision=2,
        policy="F",
        route="M",
        source="model",
        detection=False,
        intel=["zergling"],
    )
    live = dict(session_id="s", control_revision=2, campaign=board())
    assert rejection(live, draft) is None
    assert rejection(dict(live, control_revision=3), draft) == "control"
    assert rejection(dict(live, session_id="new"), draft) == "session"
    assert rejection(dict(live, campaign=dict(board(), **update)), draft) == reason


def test_persistent_ring_flank_avoids_path_and_never_follows_behind():
    from runtime.deployment import intercept

    front = line()
    goal = Point2(35, 11)
    zone = ("LIBERATORTARGETMORPHPERSISTENT", Point2(19, 11), 5.0)
    w = replace(state(t=10, units=front), hazards=(zone,))
    assert intercept(front[1].pos, Point2(1, 1), [zone]) is None
    assert intercept(front[1].pos, goal, [zone]) == zone[1]
    orders = deploy(w, front, {}, grid(), {}, False, goal)
    assert len(orders) == len(front)
    for role, end in orders.values():
        assert role == "bypass" and end.distance(zone[1]) > 6
    assert not deploy(w, front, {}, grid(), {}, True, goal)
    assert not deploy(replace(w, hazards=()), front, {}, grid(), {}, False, goal)


def test_escape_move_survives_flow_refresh_but_not_takeover():
    from game.events import Intent
    from runtime.fire_control import coordinate

    p, w, s = field(energy=0)
    p.config.strategy_instance_id = "main"
    p.executor = SimpleNamespace(strategies={"main": s})
    p.groups.get = lambda gid: SimpleNamespace(status="active")
    p.port = SimpleNamespace(map_geometry=grid())
    s.variables["_battle"] = dict(goal_kind="attack", decision={"time": 100, "target": [32, 10]})
    s.variables["_arsenal"]["stim"] = False
    front = line()
    w = replace(w, units=tuple(front), hazards=(("PSISTORMPERSISTENT", Point2(12, 11), 1.75),), buildings=())
    first = Intent(kind="attack", unit_refs=tuple(u.unit_ref for u in front), reason="flow", target=Point2(32, 10))
    moves = coordinate(p, w, [first])
    assert moves and all(i.reason == "contact_dodge" for i in moves)
    s.variables["_battle"]["decision"]["time"] = 100.18
    w = replace(w, game_time=100.18, units=tuple(replace(u, orders=({"ability": "MOVE"},)) for u in front))
    assert not coordinate(p, w, [first])
    s.active_step_id = "retreat"
    assert first in coordinate(p, w, [first])


def test_engaged_plan_window_waits_for_calm_and_early_evidence():
    b = board()
    trial = PlanTrial()
    assert not trial.ready(b)
    assert not trial.ready(dict(b, now=215, exchange={"attackers": 1}))
    assert not trial.ready(dict(b, now=217, exchange={"firing": 3}))
    assert not trial.ready(dict(b, now=218, sightings={"LIGHT": {"age": 35}}))
    assert trial.ready(dict(b, now=219))


def test_fast_prompt_uses_observed_state_without_identifiers():
    from planning.combined import question

    b = board()
    b.update(bases=1, minerals=350, gas=70, marines=16, marauders=2)
    b["arsenal"].update(tank=1, med=1)
    with_metadata = dict(b, seed=737, map="secret", opponent="other")
    text = question(b)
    assert text == question(with_metadata)
    assert "zergling" in text and "T3/1/3(850/550)" in text and "350/70" in text
    assert len(text) < 200


def test_final_observation_does_not_wait_past_a_lone_command_center():
    from tests.support.repair_fixtures import building
    from tools.llm_match import final_observation

    cc = building("home", "terran/command_center")
    depot = building("supply", "terran/supply_depot")
    assert final_observation(state(t=750, buildings=[cc]))
    assert final_observation(state(t=750, buildings=[depot]))
    assert not final_observation(state(t=750, buildings=[cc, depot]))
    assert not final_observation(state(t=750, buildings=[cc], units=line()))
