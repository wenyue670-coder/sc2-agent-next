"""Field orders tested against actual ownership, visible sites and simulated movement."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import GridPos, MapLayer, Placement, Point2
from runtime.executor import FlowRuntimeExecutor
from runtime.field_ops import field_intents
from runtime.objective_director import next_search, observe_sites
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_battle_objectives import DEFAULT_GOAL, Landmarks, attacking, decide
from tests.runtime.test_reinforcement_rendezvous import FRONT, HOME, call, setup, tick
from tests.support.repair_fixtures import CATALOG, building, state

SITES = (Point2(60, 60), Point2(75, 120), Point2(130, 75))
MAP = SimpleNamespace(resource_search_points=SITES, search_points=SITES)
FOG = MapLayer("visibility", 200, 200, default=0)


def prepared(n=12):
    s, groups, world = setup(n)
    world = replace(tick(s, groups, world, 150), map_layers={"visibility": FOG})
    s.variables["_battle"]["decision"].update(target=list(DEFAULT_GOAL), reason="advantage")
    return s, groups, world


def dispatch(s, groups, world, t=150, *, tactical=MAP):
    executor = FlowRuntimeExecutor(groups, CATALOG)
    executor.strategies = {"main": s}
    return field_intents(executor, tick(s, groups, world, t), HOME, tactical, None)


def test_scout_and_reinforcements_never_compete_for_a_marine():
    s, g, w = prepared()
    (scout,) = dispatch(s, g, w)
    assert scout.kind == "attack" and scout.reason == "field_scout" and scout.target == SITES[0]
    assert scout.unit_refs[0] in g.pool.free
    batch = call(s, g, w)
    assert batch and not set(scout.unit_refs).intersection(u for i in batch for u in i.unit_refs)
    assert not dispatch(s, g, w, 151)
    assert len(g.pool.group_units("g")) == 8
    json.dumps(s.variables, allow_nan=False)


@pytest.mark.parametrize(
    "event", ["takeover", "group", "lost", "cancel", "paused", "defense", "hurt", "retreat", "timeout"]
)
def test_scout_lifetime_does_not_steal_or_duplicate_orders(event):
    s, g, w = prepared(4)
    (scout,) = dispatch(s, g, w)
    ref = scout.unit_refs[0]
    if event == "takeover":
        g.pool.user_takeover(ref)
    if event == "group":
        g.pool.lease("other", [g.pool.free[ref]])
    if event == "lost":
        w = replace(w, units=tuple(u for u in w.units if u.unit_ref != ref))
    if event == "cancel":
        s.status = "CANCELLED"
    if event == "paused":
        s.status = "PAUSED"
    if event == "defense":
        s.variables["_battle"]["decision"]["reason"] = "defend_home"
    if event == "retreat":
        s.active_step_id = "retreat"
    if event == "hurt":
        w = replace(w, units=tuple(replace(u, hp=10) if u.unit_ref == ref else u for u in w.units))
    orders = [o for o in dispatch(s, g, w, 163 if event == "timeout" else 151) if ref in o.unit_refs]
    if event in {"takeover", "group", "lost"}:
        assert not orders and ref not in s.variables["_field"]["scouts"]
    elif event in {"paused", "cancel"}:
        assert len(orders) == 1 and orders[0].kind == "stop"
    else:
        assert len(orders) == 1 and orders[0].kind == "move" and orders[0].target == HOME


def test_reaching_a_site_records_a_visit_and_avoids_immediate_repeat():
    s, g, w = prepared()
    (probe,) = dispatch(s, g, w)
    w = replace(w, units=tuple(replace(u, pos=probe.target) if u.unit_ref in probe.unit_refs else u for u in w.units))
    (recall,) = dispatch(s, g, w, 152)
    assert recall.target == HOME and s.variables["_field"]["inspected"] == 1
    w = replace(w, units=tuple(replace(u, pos=HOME) if u.unit_ref in probe.unit_refs else u for u in w.units))
    (second,) = dispatch(s, g, w, 158)
    assert second.target in SITES[1:]


@pytest.mark.parametrize("blocked", ["no_map", "no_fog", "too_few", "disabled", "combat", "claimed", "early", "leased"])
def test_scout_requires_valid_spare_riflemen_and_unseen_terrain(blocked):
    s, g, w = prepared(4)
    if blocked == "no_map":
        w = replace(w, map_layers={})
    if blocked == "no_fog":
        w = replace(w, map_layers={"visibility": replace(FOG, default=2)})
    if blocked == "disabled":
        s.ir.params["adaptive"] = False
    if blocked == "too_few":
        s, g, w = prepared(2)
    if blocked == "claimed":
        s.variables["_reinforcement_batch"] = {"refs": list(g.pool.free)}
    if blocked == "combat":
        w = replace(w, units=(*w.units, soldier("enemy", owner=1, x=11, y=10)))
    if blocked == "leased":
        for ref in list(g.pool.free):
            g.pool.user_takeover(ref)
    assert not dispatch(s, g, w, 119 if blocked == "early" else 150)


def test_only_lagging_members_with_no_progress_receive_a_rally():
    s, g, w = prepared(0)
    w = replace(w, units=tuple(replace(u, pos=Point2(50, 50)) if u.unit_ref == "f0" else u for u in w.units))
    assert not dispatch(s, g, w)
    assert not dispatch(s, g, w, 157)
    (order,) = dispatch(s, g, w, 158)
    assert order.unit_refs == ("f0",) and order.target == FRONT and order.reason == "field_rally"
    assert s.variables["_field"]["diverted"] == ["f0"]
    assert not dispatch(s, g, w, 159)
    (detour,) = dispatch(s, g, w, 166)
    assert detour.target == SITES[0]
    g.pool.user_takeover("f0")
    assert not dispatch(s, g, w, 174)
    assert not s.variables["_field"]["diverted"]


@pytest.mark.parametrize("case", ["split", "combat", "moving", "retreat"])
def test_no_rally_if_no_safe_core_or_already_making_progress(case):
    s, g, w = prepared(0)
    ids = {"f0", "f1", "f2", "f3"} if case == "split" else {"f0"}
    w = replace(w, units=tuple(replace(u, pos=Point2(30, 30)) if u.unit_ref in ids else u for u in w.units))
    assert not dispatch(s, g, w)
    if case == "moving":
        w = replace(w, units=tuple(replace(u, pos=Point2(33, 33)) if u.unit_ref in ids else u for u in w.units))
    if case == "combat":
        s.variables["_battle"]["decision"]["local_enemy_power"] = 50
    if case == "retreat":
        s.active_step_id = "retreat"
    assert not dispatch(s, g, w, 160)


def test_observation_expires_and_visible_contradictions_override_fog():
    b = building("h", "zerg/hatchery", owner=1)
    memory = {}
    assert "h" in observe_sites(memory, state(t=1, buildings=[b]))
    assert "h" in observe_sites(memory, state(t=31))
    assert not observe_sites(memory, state(t=62))
    observe_sites(memory, state(t=75, buildings=[b]))
    assert not observe_sites(memory, replace(state(t=76), map_layers={"visibility": replace(FOG, default=2)}))
    observe_sites(memory, state(t=83, buildings=[b]))
    assert not observe_sites(memory, state(t=0))


def test_new_structure_overrides_a_frozen_march_but_defense_still_wins():
    s = attacking()
    troops = [soldier(str(i), x=60, y=60) for i in range(12)]
    decide(s, 100, troops=troops, visible=0)
    b = replace(building("h", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(85, 85), 5))
    result = decide(s, 104, troops=troops, structures=[b], visible=2)
    assert result["_battle_target"] == b.placement.center
    assert s.variables["_battle"]["decision"]["redirected"]
    assert (
        decide(s, 105, troops=troops, structures=[b], enemies=[soldier("intruder", owner=1, x=3, dps=150)])[
            "_battle_target"
        ]
        == HOME
    )


def test_stalled_search_changes_waypoint_without_inventing_a_kill():
    s = attacking()
    terrain = Landmarks()
    terrain.resource_search_points = SITES
    front = [soldier(str(i), x=35, y=35) for i in range(12)]
    for t in (100, 110, 129):
        assert decide(s, t, troops=front, tactical=terrain, visible=0)["_battle_target"] == DEFAULT_GOAL
    changed = decide(s, 130, troops=front, tactical=terrain, visible=0)
    assert changed["_battle_target"] in SITES
    assert not s.variables["_battle"]["decision"]["objective_visible_empty"]
    assert not next_search(state(), MAP, FRONT, HOME, [], scout=True)


@pytest.mark.parametrize("pressure,ready", [(0, True), (90, True), (150, False)])
def test_contact_does_not_starve_support_but_an_outmatched_wave_cannot_request_it(pressure, ready):
    s, g, w = prepared(8)
    d = s.variables["_battle"]["decision"]
    d.update(local_enemy_power=pressure, own_power=160, reason="assemble_wave")
    assert not dispatch(s, g, w, tactical=None)
    support = call(s, g, w)
    assert bool(support) == ready
    if ready:
        assert len(support[0].unit_refs) == 8
        assert support[0].target == FRONT and not set(support[0].unit_refs).intersection(g.get("g").leased_units)


def test_three_idle_recruits_can_reach_a_safe_established_push():
    s, g, w = prepared(5)
    g.refill_from_pool("g", anchor=FRONT, free_units=g.pool.free_units()[:2])
    assert not dispatch(s, g, w, tactical=None)
    (support,) = call(s, g, w)
    assert len(support.unit_refs) == 3 and support.target == FRONT
    assert not call(s, g, tick(s, g, w, 151))
    moved = replace(
        w,
        units=tuple(replace(u, pos=Point2(110, 110)) if u.unit_ref in g.get("g").leased_units else u for u in w.units),
    )
    (shifted,) = call(s, g, tick(s, g, moved, 163))
    assert shifted.target == Point2(110, 110)
    assert len(g.get("g").leased_units) == 10


def test_scouter_intel_has_ttl_and_remains_separate_from_attack_orders():
    from api.quick_advice import QUESTION, options

    assert QUESTION.search("现在应该如何收尾？")
    snapshot = {"forecast": {"operations": {"scouting": 1, "remembered": 2, "lagging": 2, "reinforcing": 4}}}
    replies = options(snapshot)
    assert {"rally", "recheck", "join"}.issubset(replies) and "objective" not in replies
    snapshot["forecast"]["operations"] = {"scouting": 1}
    assert "probe" in options(snapshot) and "scout" not in options(snapshot)
    snapshot["forecast"]["operations"] = {"visible": 1}
    assert "objective" in options(snapshot) and "recheck" not in options(snapshot)


def test_scout_prefers_unexplored_resource_to_closer_old_fog():
    cells = [[1] * 200 for _ in range(200)]
    cells[120][75] = 0
    w = replace(state(), map_layers={"visibility": replace(FOG, cells=tuple(tuple(row) for row in cells))})
    assert next_search(w, MAP, HOME, HOME, [], scout=True) == SITES[1]
    assert next_search(w, MAP, HOME, HOME, [SITES[1]], scout=True) == SITES[0]


def test_recovered_anchor_only_counts_nearby_infantry_in_the_fight():
    from runtime.battle_strength import main_body

    s = attacking()
    core = [soldier(str(i), x=65, y=65) for i in range(8)]
    scattered = [*core, soldier("lost", x=5, y=5)]
    assert main_body(scattered) == core[0].pos
    assert main_body(core) is None
    decide(s, 100, troops=core)
    power = s.variables["_battle"]["decision"]["own_power"]
    decide(s, 110, troops=scattered)
    detail = s.variables["_battle"]["decision"]
    assert detail["in_formation"] == 8 and detail["own_power"] == power


@pytest.mark.parametrize("front_n,needed", [(8, 8), (10, 3), (12, 3)])
def test_probe_cannot_break_a_ready_cohort(front_n, needed):
    s, g, w = prepared(front_n - 8 + needed)
    if front_n > 8:
        g.refill_from_pool("g", anchor=FRONT, free_units=g.pool.free_units()[: front_n - 8])
    s.variables["_battle"]["decision"]["local_enemy_power"] = 90 if front_n == 8 else 0
    assert not dispatch(s, g, w)
    assert sum(len(i.unit_refs) for i in call(s, g, w)) == needed


def test_stranded_return_does_not_block_other_recruits_or_force_immediate_retry():
    s, g, w = prepared(24)
    assert not dispatch(s, g, w, tactical=None)
    first = {r for i in call(s, g, w) for r in i.unit_refs}
    assert len(first) == 16
    d = s.variables["_battle"]["decision"]
    d["reason"] = "defend_home"
    assert call(s, g, tick(s, g, w, 151))[0].reason == "reinforce_recall"
    d["reason"] = "advantage"
    assert call(s, g, tick(s, g, w, 225))[0].reason == "reinforce_recall"
    assert not call(s, g, tick(s, g, w, 226))
    assert "_reinforcement_batch" not in s.variables
    second = {r for i in call(s, g, tick(s, g, w, 227)) for r in i.unit_refs}
    assert len(second) == 8 and second.isdisjoint(first)


@pytest.mark.parametrize(
    "phase,description", [("regroup", "正在重组"), ("retreat", "正在撤退"), ("attack", "复核建筑旧址")]
)
def test_field_review_keeps_the_scout_trail_across_wave_transitions(phase, description):
    from api.quick_advice import options
    from planning.battlefield import brief
    from tests.core.test_forward_reinforcements import prepared as live

    p, _, _ = live()
    s = p.executor.strategies["main"]
    s.active_step_id = phase
    d = s.variables["_battle"]["decision"]
    d.update(known_sites=1, visible_sites=0)
    d["field"].update(site="memory", launched=8, checked=4, scouting=0)
    snapshot = p.control.telemetry()
    ops = snapshot["forecast"]["operations"]
    assert ops["status"] == description and ops["remembered"] == 1
    assert "recheck" in options(snapshot) and "scout" not in options(snapshot)
    prompt = brief({**snapshot, "players": {0: {"supply_used": 77, "supply_cap": 87}}})
    assert "累计派出侦察 8 次，到点 4 次" in prompt and "1 处旧情报" in prompt


def test_closing_question_adds_prioritization_without_overriding_defense():
    from api.quick_advice import consult

    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        return json.dumps({"priorities": ["recheck"]})

    client = SimpleNamespace(complete=answer)
    snapshot = {"forecast": {"operations": {"remembered": 1}}}
    assert "恢复视野" in consult(client, snapshot, "", "如何收尾？")
    assert "空闲兵营只说明能生产" in prompts[-1]
    snapshot["battlefield"] = {"near_base": 1}
    assert not consult(client, snapshot, "", "现在如何收尾？")
    assert not consult(client, snapshot, "", "该怎么办？")
    assert "空闲兵营只说明能生产" not in prompts[-1]
