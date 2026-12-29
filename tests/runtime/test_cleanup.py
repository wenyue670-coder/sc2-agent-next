"""Closeout tests use observed target tags and map vision, never hidden entities."""

import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import GridPos, Placement, Point2
from game.combat import CombatProfile
from runtime.objective_director import economic_search
from runtime.user_takeover import UserTakeoverDetector
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_field_ops import FOG, FRONT, HOME, dispatch, prepared
from tests.support.repair_fixtures import building, state


def site(tag="991", x=143, hp=900):
    return replace(
        building(tag, "zerg/hatchery", owner=1),
        placement=Placement.explicit(GridPos(x, 139), 3),
        combat=CombatProfile(0, 0, 0, 0),
        hp=hp,
        hp_max=1500,
    )


def wave(n=24):
    s, g, w = prepared(n - 8)
    g.refill_from_pool("g", anchor=FRONT, free_units=g.pool.free_units())
    w = replace(
        w,
        units=tuple(replace(u, pos=FRONT) for u in w.units),
        buildings=(site(), site("992", 127, 270)),
        map_layers={"visibility": replace(FOG, default=2)},
    )
    d = s.variables["_battle"]["decision"]
    d.update(target=list(FRONT), own_power=500)
    return s, g, w


def test_split_only_once_and_retarget_only_when_there_is_fresh_evidence():
    s, g, w = wave()
    orders = dispatch(s, g, w)
    refs = [r for o in orders for r in o.unit_refs]
    assert len(refs) == len(set(refs)) <= int(24 * 0.65)
    assert {o.target for o in orders} == {"991", "992"}
    assert all(o.kind == "focus_fire" and o.params.get("require_enemy") for o in orders)
    assert set(refs) == set(s.variables["_field"]["diverted"])
    assert s.variables["_battle"]["decision"]["field"]["lagging"] == 0
    assert not dispatch(s, g, w, 151)
    surviving = replace(w, buildings=(site(hp=700),))
    orders = dispatch(s, g, surviving, 152)
    assert orders and all(i.target == FRONT and i.kind == "attack" for i in orders)
    assert all(j["target"] == "991" for j in s.variables["_field"]["finishing"].values())
    json.dumps(s.variables, allow_nan=False)


@pytest.mark.parametrize(
    "reason", ["enemy", "damage", "danger", "lost", "shift", "vision", "flee", "contact", "defend", "disabled"]
)
def test_stop_focusing_on_change(reason):
    s, g, w = wave()
    dispatch(s, g, w)
    b = s.variables["_battle"]
    d = b["decision"]
    if reason == "enemy":
        w = replace(w, units=(*w.units, soldier("enemy", x=138, y=138, owner=1)))
    if reason == "damage":
        b["_pursuit_damage_at"] = 151
    if reason == "danger":
        d["local_enemy_power"] = 300
    if reason == "lost":
        w = replace(w, buildings=())
    if reason == "shift":
        d["target"] = [10, 10]
    if reason == "vision":
        w = replace(w, map_layers={"visibility": FOG})
    if reason == "flee":
        s.active_step_id = "retreat"
    if reason == "defend":
        d["reason"] = "defend_home"
    if reason == "contact":
        d["focus_ref"] = "other"
    if reason == "disabled":
        s.ir.params["adaptive"] = False
    orders = dispatch(s, g, w, 151)
    assert all(o.kind != "focus_fire" for o in orders)
    assert not s.variables["_field"].get("finishing")
    if reason in {"flee", "disabled", "defend", "contact"}:
        assert not orders


def test_early_wave_and_weak_team_do_not_split():
    for n in (8, 12, 15):
        s, g, w = wave(n)
        assert not dispatch(s, g, w)
    s, g, w = wave()
    w = replace(w, units=tuple(replace(u, hp=10) for u in w.units))
    assert not dispatch(s, g, w)


def test_player_reclaims_a_member_even_if_releasing_a_failed_target():
    s, g, w = wave()
    first = dispatch(s, g, w)
    ref = first[0].unit_refs[0]
    g.pool.user_takeover(ref)
    later = dispatch(s, g, w, 158)
    assert later and ref not in {r for o in later for r in o.unit_refs}
    assert ref not in s.variables["_field"]["diverted"]
    assert all(o.reason == "field_resume" for o in later)


def test_focus_echo_and_a_genuine_change_of_enemy_are_distinct():
    s, g, w = wave()
    order = dispatch(s, g, w)[0]
    detector = UserTakeoverDetector()
    detector.register_intent(order)
    ref = order.unit_refs[0]
    assert not detector.check_unit(ref, [{"ability": "ATTACK", "target_tag": int(order.target)}], 151)
    assert not detector.check_unit(ref, [{"ability": "ATTACK", "target": order.target}], 151.5)
    assert detector.check_unit(ref, [{"ability": "ATTACK", "target_tag": 781}], 152)


def test_real_driver_can_resolve_a_visible_structure_and_reject_missing_tag():
    from driver.real_game_port import _make_driver_bot
    from tests.driver.test_supply_placement_guard import driver_fixture

    fake, _, _ = driver_fixture()
    cls = type(_make_driver_bot(None, None, fake.catalog, fake.policy))
    target = SimpleNamespace(tag=1234, is_visible=True, is_enemy=True)
    fake.enemy_structures = [target]
    assert cls._target_unit(fake, "1234") is target
    assert cls._target_unit(fake, "1235") is None


def test_expansion_routes_rank_enemy_landmarks_and_spread_probes():
    a, other = Point2(122, 150), Point2(150, 115)
    mapping = SimpleNamespace(
        region_center=lambda _: Point2(150, 150), resource_search_points=(Point2(22, 22), a, other)
    )
    w = replace(state(), map_layers={"visibility": FOG})
    assert economic_search(w, mapping, HOME, []) == a
    assert economic_search(w, mapping, HOME, [a], partner=a) == other
    assert economic_search(w, mapping, HOME, [], recent=(other,)) == other
    worker = replace(soldier("enemy", owner=1, x=150, y=116), type_ref="zerg/drone")
    assert economic_search(replace(w, units=(worker,)), mapping, HOME, []) == other
    assert economic_search(replace(w, map_layers={}), mapping, HOME, []) is None
    assert economic_search(replace(w, map_layers={"visibility": replace(FOG, default=2)}), mapping, HOME, []) is None


def test_check_a_remembered_site_by_point_then_return_on_reaching_it():
    s, g, w = wave()
    loc = Point2(106, 125)
    w = replace(w, buildings=(), map_layers={"visibility": FOG})
    s.variables["_battle"]["sites"] = {"lost": {"at": 102, "type": "zerg/hatchery", "point": list(loc)}}
    (probe,) = dispatch(s, g, w)
    assert probe.target == loc and probe.kind == "attack" and len(probe.unit_refs) == 4
    assert s.variables["_battle"]["decision"]["endgame"]["checking"] == 4
    assert not dispatch(s, g, w, 151)
    w = replace(w, units=tuple(replace(u, pos=loc) if u.unit_ref in probe.unit_refs else u for u in w.units))
    (returning,) = dispatch(s, g, w, 162)
    assert returning.target == FRONT and returning.reason == "field_resume"
    assert not s.variables["_field"].get("finishing")


def test_real_pipeline_keeps_group_attack_and_direct_fire_disjoint():
    from api.quick_advice import options
    from tests.core.test_sustain_cycle import feed, pipeline, rally
    from tests.support.repair_fixtures import raw

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 24)
    s, _ = feed(p, port, 10, 24, pos=rally(p))
    soldiers = [soldier(f"m{i}", x=160, y=160) for i in range(24)]
    sites = [
        replace(site(str(900 + i), x, hp), placement=Placement.explicit(GridPos(x, 159), 3))
        for i, (x, hp) in enumerate(((162, 910), (153, 280)))
    ]

    def run(t, army):
        port.clear()
        gs = replace(state(t=t, units=army, buildings=sites), map_layers={"visibility": replace(FOG, default=2)})
        p.on_raw_state(raw(gs))
        return list(port.submitted)

    orders = run(11, soldiers)
    focus = {ref: o.target for o in orders if o.kind == "focus_fire" for ref in o.unit_refs}
    move = {ref for o in orders if o.kind == "attack" for ref in o.unit_refs}
    assert set(focus.values()) == {"900", "901"} and move and not move.intersection(focus)
    assert len(move) + len(focus) == 24
    info = p.control.telemetry()
    assert "finish" in options(info) and "集火 2 座建筑" in info["forecast"]["summary"]
    echo = [
        replace(u, orders=({"ability": "ATTACK", "target_tag": int(focus[u.unit_ref])},)) if u.unit_ref in focus else u
        for u in soldiers
    ]
    assert not any(o.kind == "focus_fire" for o in run(12, echo))
    assert not p.pool.user_leased
    sites.clear()
    resumed = run(13, echo)
    assert set(focus) == {r for o in resumed if o.reason == "field_resume" for r in o.unit_refs}
    assert s.status == "RUNNING"


def test_repeated_failed_focus_backs_off_per_building_and_observes_shields():
    s, g, w = wave()
    b = site()
    w = replace(w, buildings=(replace(b, combat=replace(b.combat, shields=60)),))
    assert dispatch(s, g, w)[0].kind == "focus_fire"
    assert not dispatch(s, g, replace(w, buildings=(b,)), 156)
    assert not dispatch(s, g, w, 158)
    assert dispatch(s, g, w, 164)[0].reason == "field_resume"
    assert not dispatch(s, g, w, 169)
    assert dispatch(s, g, w, 177)[0].kind == "focus_fire"


def test_no_focus_fire_toward_units_without_anti_air_weapons():
    s, g, w = wave()
    b = site()
    w = replace(
        w,
        buildings=(replace(b, combat=replace(b.combat, flying=True)),),
        units=tuple(replace(u, combat=replace(u.combat, air_dps=0)) for u in w.units),
    )
    assert not dispatch(s, g, w)


def test_no_unknown_target_claim_when_a_scout_has_to_turn_back():
    s, g, w = prepared(4)
    (probe,) = dispatch(s, g, w)
    enemy = soldier("threat", x=16, y=16, owner=1)
    w = replace(w, units=(*w.units, enemy))
    (order,) = dispatch(s, g, w, 151)
    assert order.target == HOME and order.unit_refs == probe.unit_refs
    outcomes = s.variables["_battle"]["decision"]["field"]["scout_outcomes"]
    assert outcomes["threat"] == 1 and outcomes["near_buildings"] == 0


@pytest.mark.parametrize("n,at_goal,required", [(8, False, 12), (20, False, 35), (20, True, 24), (40, False, 44)])
def test_strengthen_repeated_crossing_without_delaying_home_defense(n, at_goal, required):
    from tests.runtime.test_battle_objectives import attacking, decide

    s = attacking()
    x = 150 if at_goal else 75
    wave = [soldier(str(i), x=x, y=x) for i in range(n)]
    decide(s, 100, troops=wave)
    s.active_step_id = "retreat"
    result = decide(s, 120, troops=wave[:4])
    assert result["_battle_required"] == required
    s.active_step_id = "regroup"
    intruder = soldier("e", owner=1, x=3, dps=200)
    check = decide(s, 126, troops=wave[:4], enemies=[intruder])
    assert check["_battle_required"] == 3


@pytest.mark.parametrize(
    "loss,busy,minerals,count,expected",
    [(1, True, 700, 4, 5), (1, False, 700, 4, 4), (1, True, 500, 4, 4), (0, True, 700, 4, 4), (1, True, 900, 6, 6)],
)
def test_bounded_replacement_capacity_after_losses(loss, busy, minerals, count, expected):
    from core.strategy_policy import strategy_macro
    from runtime.macro import MacroConfig
    from tests.runtime.test_adaptive_battle import runtime

    s = runtime()
    s.variables["_battle"] = {"outmatched_waves": loss}
    gs = state(
        t=240,
        minerals=minerals,
        buildings=[
            building(str(i), "terran/barracks", queue=["terran/marine"] if busy or i else []) for i in range(count)
        ],
    )
    assert strategy_macro(MacroConfig(), "sustain_push", gs, s).production_building_target == expected


def test_report_distinguishes_probe_returns_from_marching_reinforcements():
    from planning.battlefield import brief
    from tests.core.test_forward_reinforcements import prepared as live

    p, _, _ = live()
    s = p.executor.strategies["main"]
    s.variables["_battle"]["decision"]["field"].update(reinforcing=13, returning=2)
    info = p.control.telemetry()
    prompt = brief({**info, "players": {0: {"supply_used": 54, "supply_cap": 71}}})
    assert "前往主力的增援 13 人" in prompt
    assert "返回基地的侦察兵 2 人" in prompt
    assert "主力无需等他们合流" in prompt


@pytest.mark.parametrize(
    "owner,ability,expected",
    [(0, "TERRANBUILD_BARRACKS", 5), (1, "TERRANBUILD_BARRACKS", 6), (0, "TERRANBUILD_SUPPLYDEPOT", 6)],
)
def test_do_not_double_book_a_barracks_on_the_way_to_its_foundation(owner, ability, expected):
    from core.strategy_policy import strategy_macro
    from runtime.macro import MacroConfig
    from tests.runtime.test_adaptive_battle import runtime
    from tests.support.repair_fixtures import unit

    s = runtime()
    s.variables["_battle"] = {"failed_waves": 1}
    bars = [building(str(i), "terran/barracks", queue=["terran/marine"]) for i in range(5)]
    scv = unit("worker", "terran/scv", owner=owner, orders=({"ability": ability},))
    w = state(t=340, minerals=700, buildings=bars, units=[scv])
    assert strategy_macro(MacroConfig(), "sustain_push", w, s).production_building_target == expected
    assert strategy_macro(MacroConfig(), "sustain_push", replace(w, units=()), s).production_building_target == 6


def test_fixed_target_switch_also_disables_detachments():
    s, g, w = wave()
    s.variables["_battle"]["decision"]["can_finish"] = False
    assert not dispatch(s, g, w)
    assert not s.variables["_field"].get("finishing")


def test_return_tile_avoids_occupied_command_center_and_unreachable_cells():
    from runtime.field_ops import _rally_tile

    home = Point2(142.5, 33.5)
    open_cell = Point2(136, 36)
    covered = Point2(144, 40)
    tactical = SimpleNamespace(reachable_search_cells=(home, covered, open_cell, Point2(132, 40)))
    field = {}
    gs = state(buildings=[site(x=143)])
    assert _rally_tile(field, gs, None, home) == home
    depot = replace(building("b", "terran/supply_depot"), placement=Placement.explicit(GridPos(143, 39), 2))
    gs = state(buildings=[depot])
    assert _rally_tile(field, gs, tactical, home) == open_cell
    # A new foundation invalidates the cached terrain candidate.
    ob = replace(depot, building_ref="d", placement=Placement.explicit(GridPos(135, 35), 2))
    assert _rally_tile(field, replace(gs, buildings=(depot, ob)), tactical, home) == home


def test_scout_and_cohort_return_to_open_ground_within_home_radius():
    from tests.runtime.test_field_ops import SITES
    from tests.runtime.test_reinforcement_rendezvous import call, tick

    s, g, w = prepared()
    tile = Point2(6, 4)
    tactical = SimpleNamespace(resource_search_points=SITES, search_points=SITES, reachable_search_cells=(tile,))
    (scout,) = dispatch(s, g, w, tactical=tactical)
    assert call(s, g, w)
    s.active_step_id = "retreat"
    (recall,) = dispatch(s, g, w, 151, tactical=tactical)
    assert recall.target == tile and recall.unit_refs == scout.unit_refs
    orders = call(s, g, tick(s, g, w, 151))
    assert orders and all(i.target == tile and i.reason == "reinforce_recall" for i in orders)


@pytest.mark.parametrize(
    "guard", ["clear", "armed", "nearby", "hurt", "fog", "small", "static", "far", "defense", "unknown"]
)
def test_worker_screen_may_not_pin_a_superior_wave_to_an_empty_base(guard):
    from tests.runtime.test_battle_objectives import attacking, decide

    s = attacking()
    aim = Point2(33.5, 138.5)
    troops = [soldier(str(i), x=aim.x, y=aim.y) for i in range(19 if guard == "small" else 37)]
    workers = [replace(soldier("d" + str(i), owner=1, x=34, y=140, dps=4), type_ref="zerg/drone") for i in range(6)]
    remote = replace(
        site(), type_ref="zerg/extractor", placement=Placement.explicit(GridPos(23, 109 if guard != "far" else 70), 3)
    )
    structures = [remote]
    if guard == "armed":
        workers.append(soldier("m", owner=1, x=29, y=122))
    if guard == "unknown":
        workers.append(replace(soldier("m", owner=1, x=29, y=122), combat=None))
    if guard == "nearby":
        structures.append(replace(site("123"), placement=Placement.explicit(GridPos(33, 138), 3)))
    if guard == "static":
        structures.append(
            replace(site("s"), placement=Placement.explicit(GridPos(29, 120), 3), combat=CombatProfile(20, 6, 0, 0))
        )
    if guard == "defense":
        workers.append(soldier("base", owner=1, x=0, dps=250))
    s.variables["_battle"] = {
        "goal_kind": "attack",
        "goal": list(aim),
        "phase": "attack",
        "_pursuit_damage_at": 539 if guard == "hurt" else 534.64,
    }
    target = decide(
        s, 540.18, target=aim, troops=troops, structures=structures, enemies=workers, visible=0 if guard == "fog" else 2
    )["_battle_target"]
    if guard == "clear":
        assert target == remote.placement.center
        assert s.variables["_battle"]["decision"]["worker_bypass"]
    elif guard == "defense":
        assert target == HOME
    else:
        assert target == aim
