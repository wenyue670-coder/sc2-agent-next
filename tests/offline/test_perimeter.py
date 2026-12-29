"""Live pipeline boundaries for fallback, escort, detours and arrival evidence."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import GridPos, MapLayer, Point2
from game.events import Intent
from runtime.fire_zones import Zone, corridor
from runtime.flank import safe_step, turn
from runtime.line_defense import orders, prepare
from runtime.maneuver import advance
from runtime.perimeter import rear
from runtime.support import escort
from tests.offline.test_contact_plans import attackers, line
from tests.offline.test_depth_defense import scene
from tests.offline.test_maneuver import firing, grid, pair
from tests.support.repair_fixtures import building, state
from tools.contact_trial import ContactTrace


def broken(second=True):
    p, w, s = scene(n=3, attack=16)
    halls = list(w.buildings)
    if second:
        hall = halls[0]
        halls.append(replace(hall, building_ref="other", placement=type(hall.placement).explicit(GridPos(10, 38), 5)))
    w = replace(w, units=tuple(u for u in w.units if u.owner == 0) + tuple(attackers(27, x=17)), buildings=tuple(halls))
    return p, w, s


def tick(p, w, s, t):
    w = replace(w, game_time=t)
    s.variables["_battle"]["decision"]["time"] = s.variables["_arsenal"]["now"] = t
    prepare(p, w, s, [])
    return w


@pytest.mark.parametrize("second", [True, False])
def test_hold_the_safer_line_until_reinforced(second):
    p, w, s = broken(second)
    prepare(p, w, s, [])
    record = s.variables["_line"]
    note = s.variables["_battle"]["decision"]["defense_line"]
    assert note["phase"] == "fallback" and note["yielded"] is second
    goal = Point2(*note["rally"])
    assert goal in p._tactical.reachable_search_cells and min(goal.distance(u.pos) for u in w.units if u.owner > 0) > 7
    focus = Intent(kind="focus_fire", unit_refs=("0", "other"), target="e1", reason="contact_focus_fire")
    dodge = Intent(kind="move", unit_refs=("1",), target=Point2(2, 2), reason="contact_dodge")
    out = orders(s, w, [focus, dodge])
    assert dodge in out and next(i for i in out if i.kind == "focus_fire").unit_refs == ("other",)
    assert {i.unit_refs[0] for i in out if i.kind == "move" and i.target == goal} == {"0", "2"}
    assert any(i.kind == "move" and i.reason == "escort_battery" for i in escort(p, w, s, []))
    w = replace(w, units=tuple(u for u in w.units if u.owner == 0))
    tick(p, w, s, 101)
    assert record["fall"]["rally"] == list(goal)
    tick(p, w, s, 105)
    assert "fall" not in record and record["phase"] != "fallback"


def test_lost_station_and_revision_change_clear_old_retreat():
    p, w, s = broken()
    p.pool.user_leased.add("0")
    prepare(p, w, s, [])
    line = s.variables["_line"]
    assert "0" not in line["jobs"] and line["station"] != line["base"]
    tick(p, replace(w, buildings=w.buildings[:1]), s, 101)
    assert line["station"] == line["base"]
    p.control.revision += 1
    prepare(p, w, s, [])
    assert not line


def test_no_safe_tile_no_imaginary_retreat():
    p, w, s = broken(False)
    t = SimpleNamespace(reachable_search_cells=[Point2(16, 12)])
    assert not rear(t, w, Point2(12, 12), [Point2(12, 12)], attackers(10, x=16))
    prepare(p, w, s, [])
    old = Point2(*s.variables["_line"]["fall"]["rally"])
    tick(p, replace(w, hazards=(("STORM", old, 3.0),)), s, 101)
    assert Point2(*s.variables["_line"]["fall"]["rally"]).distance(old) > 4.5


def test_healthy_force_and_workers_do_not_trigger_retreat():
    p, w, s = scene(n=25, attack=16)
    for enemy in [attackers(10), [replace(e, type_ref="terran/scv") for e in attackers(30)]]:
        tick(p, replace(w, units=tuple(u for u in w.units if u.owner == 0) + tuple(enemy)), s, 100)
        assert s.variables["_line"]["phase"] == "breach"


def test_cover_uses_actual_tank_positions_and_substitutes_after_takeover():
    p, w, s = scene(14, attack=28)
    real = {"tank": Point2(8, 6), "second": Point2(9, 19)}
    w = replace(
        w,
        units=tuple(
            replace(u, pos=real[u.unit_ref], type_ref="unknown/siegetanksieged") if u.unit_ref in real else u
            for u in w.units
        ),
    )
    prepare(p, w, s, [])
    line = s.variables["_line"]
    assert len(line["pairs"]) == 4 and set(line["pairs"].values()) == set(real)
    for ref, tag in line["pairs"].items():
        assert Point2(*line["jobs"][ref][1]).distance(real[tag]) < 6
    old = next(iter(line["pairs"]))
    p.pool.user_leased.update({old, "second"})
    tick(p, w, s, 101)
    assert old not in line["pairs"] and set(line["pairs"].values()) == {"tank"}


def test_flank_has_an_early_warning_and_excludes_hot_shortcuts():
    zones = [Zone(Point2(z.center.x + 16, z.center.y), z.reach, z.heavy, z.name) for z in pair()]
    assert corridor(Point2(10, 30), Point2(70, 30), zones)["ahead"] > 18
    assert not safe_step(Point2(18, 30), Point2(32, 30), pair())
    assert not safe_step(Point2(18, 30), Point2(70, 30), [])
    assert safe_step(Point2(8, 30), Point2(8, 42), pair())


def test_flank_preserves_emergency_commands_and_valid_moves():
    moves = {"0": ("dodge", Point2(2, 2)), "1": ("stage", Point2(2, 2))}
    group = line(8)
    step = Point2(18, 20)
    m = {}
    turn(state(t=100), group, step, moves, {"2"}, m)
    assert moves["0"][0] == "dodge" and moves["1"] == ("flank", step) and "2" not in moves
    locked = set()
    turn(state(t=100.5), [replace(u, orders=({"ability": "MOVE"},)) for u in group], step, {}, locked, m)
    assert "1" in locked and "0" not in locked


def test_broken_front_withdraws_before_starting_route():
    info = {}
    m = {}
    advance(
        m,
        state(t=400, units=firing()),
        grid(),
        Point2(2, 2),
        Point2(17, 30),
        Point2(63, 30),
        line(10),
        150,
        lambda p: 600,
        info,
        enabled=True,
        can_search=False,
    )
    assert info["disengage"] and info["route_event"] == "unsafe_contact" and not m["maneuver"].get("route")


def test_followup_measures_visible_hp_and_never_infers_a_kill_from_fog():
    events = []
    m = SimpleNamespace(now=100, log=lambda k, **kw: events.append((k, kw)))
    t = ContactTrace()
    vision = MapLayer("visibility", 80, 80, default=2)
    site = building("cc", "terran/command_center", owner=1)
    w = replace(state(t=100, buildings=[site]), map_layers={"visibility": vision})
    t.progress(m, w, dict(time=100, route_event="arrived", target=[12, 12]))
    m.now += 1
    w = replace(w, buildings=(replace(site, hp=53),))
    t.progress(m, replace(w, map_layers={}), {})
    assert len(events) == 1
    t.progress(m, w, {})
    assert events[-1][1]["previous"] == 100 and events[-1][1]["hp"] == 53
    t.progress(m, w, dict(reason="defend_home"))
    assert not t.watch


def test_remote_reinforcements_face_the_enemy_instead_of_walking_through_it():
    p, w, s = broken(False)
    w = replace(
        w, units=tuple(replace(u, pos=Point2(63, 12)) if u.owner == 0 and u.unit_ref.isdigit() else u for u in w.units)
    )
    prepare(p, w, s, [])
    line = s.variables["_line"]
    assert set(job[0] for job in line["jobs"].values()) == {"relief"}
    assert line["fall"]["approach"] != line["fall"]["rally"]
    assert all(i.kind == "attack" and i.target.x > 24 for i in orders(s, w, []))
    other = tick(p, w, s, 103)
    assert all(i.kind == "attack" for i in orders(s, other, []))


def test_no_move_spam_when_native_target_already_matches():
    p, w, s = broken()
    prepare(p, w, s, [])
    q = s.variables["_line"]["fall"]["rally"]
    prior = ({"ability": "MOVE", "target_point": dict(x=q[0], y=q[1])},)
    w = replace(w, units=tuple(replace(u, orders=prior) if u.unit_ref == "0" else u for u in w.units))
    assert all("0" not in i.unit_refs for i in orders(s, w, []))


def test_formation_warning_requires_a_real_visible_firing_group():
    from runtime.flank import formation_warning

    group = [Zone(Point2(27, 24 + i * 0.2), 6, False, "marine") for i in range(6)]
    start, end = Point2(10, 30), Point2(67, 30)
    assert not formation_warning(start, end, group[:4])
    assert formation_warning(start, end, group)["reason"] == "formation"
    assert not formation_warning(start, Point2(10, 72), group)


def test_short_turn_requires_moving_away_and_no_damage():
    from runtime.flank import clearing

    m = {"maneuver": {"route": {"start": 100}}}
    info = {"turn": True, "leg": [2, 30]}
    w = state(t=101, units=firing())
    start = Point2(8, 30)
    assert clearing(w, start, info, m, 100, 125)
    assert not clearing(w, start, info, m, 100, 160)
    assert not clearing(w, start, dict(info, leg=[25, 30]), m, 100, 125)
    assert not clearing(replace(w, game_time=106), start, info, m, 100, 125)
    m["_pursuit_damage_at"] = 100
    assert not clearing(w, start, info, m, 100, 125)


def test_flank_shortens_from_real_position_and_keeps_destination():
    from runtime.flank import deadline, refresh

    goal = [60, 20]
    route = dict(kind="flank", start=100, progress=105, legs=[[10, 42], [54, 42], goal], goal=goal)
    info = {}
    refresh(route, state(t=107), grid(), Point2(10, 20), info)
    assert info["replanned"]["old"] > info["replanned"]["new"] + 6
    assert route["legs"][-1] == goal and route["goal"] == goal
    assert deadline(route) == 42 and deadline(dict(route, passed=3)) == 60
    assert deadline(dict(route, kind="switch", passed=4)) == 42


def test_flank_retry_requires_a_new_first_step_and_preserves_stall_deadline():
    from runtime.flank import refresh

    route = dict(kind="flank", start=100, progress=101, legs=[[10, 40], [40, 40], [60, 20]], goal=[60, 20])
    info = {}
    refresh(route, state(t=107), grid(), Point2(10, 20), info)
    assert route["recovered"] and info["replanned"]["stalled"]
    refresh(route, state(t=113), grid(), Point2(10, 20), {})
    assert route["progress"] == 107
    unchanged = dict(route, legs=[[10, 40], [40, 40], [60, 20]], start=110, progress=117)
    refresh(unchanged, state(t=118, units=attackers(5, x=11)), grid(), Point2(10, 12), {})
    assert unchanged["legs"][0] == [10, 40]
