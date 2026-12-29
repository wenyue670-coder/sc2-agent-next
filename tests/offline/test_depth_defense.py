"""Closed-loop control and safety checks without a game client or model."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import MapLayer, Point2
from game.events import Intent
from planning.combined import goals, guard
from runtime.line_defense import garrison, layout, orders, prepare
from runtime.maneuver import continue_lane
from runtime.support import escort
from tests.offline.test_combined_arms import field
from tests.offline.test_contact_plans import attackers, line
from tests.offline.test_maneuver import grid, no_danger


def scene(n=25, x=14, attack=None):
    p, w, s = field()
    t = grid()
    t.region_center = lambda name: Point2(70, 12)
    p._tactical = t
    p.groups.get = lambda gid: SimpleNamespace(status="active")
    front = line(n, x=x)
    p.pool.group_units = lambda gid: front
    tank = p.pool.free["tank"]
    p.pool.free["second"] = replace(tank, unit_ref="second")
    enemies = attackers(4, x=attack) if attack is not None else []
    w = replace(w, units=tuple(front + list(p.pool.free.values()) + enemies))
    s.variables["_battle"] = dict(
        attack_since=99,
        goal_kind="defend" if enemies else "attack",
        decision=dict(time=100, target=[12, 12] if enemies else [70, 12]),
    )
    return p, w, s


def test_reserves_track_current_membership_and_abilities():
    p, w, s = scene()
    p.pool.user_leased.update({"0", "tank"})
    prepare(p, w, s, [])
    record = s.variables["_line"]
    assert 0 < len(record["guards"]) <= 5 and "0" not in record["guards"] and "tank" not in record["holders"]
    assert record["guards"] == s.variables["_battle"]["reserve_refs"]
    p.control.revision += 1
    prepare(p, w, s, [])
    assert not record and not s.variables["_battle"]["reserve_refs"]


@pytest.mark.parametrize("n,size", [(12, 0), (19, 0), (20, 4), (60, 8)])
def test_garrison_has_a_limit_and_can_release(n, size):
    base = Point2(12, 12)
    guards = garrison([], line(n), base, launch=True, finish=False)
    assert len(guards) == size
    assert not garrison(guards, line(n), base, launch=True, finish=True)
    assert not garrison([], line(n, x=51), base, launch=True, finish=False)


def test_split_command_and_dodge_priority():
    p, w, s = scene()
    prepare(p, w, s, [])
    guard = s.variables["_line"]["guards"][0]
    dodge = Intent(kind="move", unit_refs=(guard,), target=Point2(15, 17), reason="contact_dodge")
    flow = Intent(
        kind="attack",
        unit_refs=tuple(u.unit_ref for u in p.pool.group_units("g")),
        target=Point2(70, 12),
        reason="flow",
    )
    result = orders(s, w, [flow, dodge])
    assert sum(guard in i.unit_refs for i in result) == 1 and dodge in result
    assert len(next(i for i in result if i.reason == "flow").unit_refs) == 20
    assert len([i for i in result if i.reason == "contact_reserve"]) == 4
    s.variables["_battle"]["decision"]["endgame"] = True
    prepare(p, w, s, [])
    assert len([i for i in orders(s, w, []) if i.reason == "contact_release"]) == 5


@pytest.mark.parametrize("left", [False, True])
def test_orientation_is_derived_from_geometry(left):
    t = grid()
    base = Point2(38, 38)
    _, w, _ = scene()
    q = layout(t, w, base, Point2(4 if left else 72, 38), 10)
    assert len({tuple(p) for p in q["tanks"]}) == 4
    assert all((p[0] < q["rally"][0]) == left for p in q["screen"])
    assert all(Point2(*p) in t.reachable_search_cells for p in q["tanks"] + q["screen"])
    assert not layout(t, w, base, base, 6)


def test_muster_has_deadline_and_mineral_line_emergency_overrides():
    p, w, s = scene(x=52, attack=34)
    prepare(p, w, s, [])
    record = s.variables["_line"]
    assert record["phase"] == "assemble" and len(record["holders"]) == 2
    assert {i.reason for i in orders(s, w, [])} == {"contact_rally"}
    s.variables["_arsenal"]["now"] = s.variables["_battle"]["decision"]["time"] = 108
    later = replace(w, game_time=108)
    prepare(p, later, s, [])
    assert record["phase"] == "defend"
    p, w, s = scene(x=52, attack=16)
    prepare(p, w, s, [])
    assert s.variables["_line"]["phase"] == "breach" and orders(s, w, []) == []


def test_prepositioned_tank_holds_in_quiet_and_releases_when_needed():
    p, w, s = scene()
    prepare(p, w, s, [])
    line = s.variables["_line"]
    assert len(line["holders"]) == 1
    ref, slot = next(iter(line["holders"].items()))

    def place(u):
        return replace(u, pos=Point2(*slot)) if u.unit_ref == ref else u

    w = replace(w, units=tuple(map(place, w.units)))
    assert any(i.reason == "escort_entrench" and ref in i.unit_refs for i in escort(p, w, s, []))
    w = replace(
        w,
        game_time=105,
        units=tuple(replace(u, type_ref="unknown/siegetanksieged") if u.unit_ref == ref else u for u in w.units),
    )
    s.variables["_arsenal"]["now"] = s.variables["_battle"]["decision"]["time"] = 105
    prepare(p, w, s, [])
    assert not any(ref in i.unit_refs for i in escort(p, w, s, []))
    s.variables["_battle"]["decision"]["endgame"] = True
    s.variables["_support"].clear()
    prepare(p, w, s, [])
    assert any(ref in i.unit_refs and i.reason == "escort_unsiege" for i in escort(p, w, s, []))


@pytest.mark.parametrize(
    "choice,rule,counter,tanks,med,reason",
    [
        ("T", "A", "AIR", 2, 0, "air_emergency"),
        ("A", "B", "UNKNOWN", 4, 2, "no_air_report"),
        ("M", "T", "HEAVY", 1, 1, "ground_firepower"),
        ("M", "B", "LIGHT", 1, 2, "escort_balance"),
        ("T", "M", "LIGHT", 4, 0, "no_medivac"),
        ("M", "T", "HEAVY", 3, 1, None),
        ("M", "M", "LIGHT", 1, 2, None),
    ],
)
def test_live_tech_constraints(choice, rule, counter, tanks, med, reason):
    b = dict(marines=22, marauders=6, counter=counter)
    assert guard(b, choice, rule, tanks, med) == reason
    assert guard(dict(b, sightings={"AIR": {"age": 8, "count": 3}}, counter="UNKNOWN"), "A", "B", 2, 1) is None
    assert goals("M", 40, 2, "LIGHT")["tank"] >= 3 and goals("A", 40, 2, "AIR")["tank"] == 0


def test_switch_chain_requires_observation_and_consumes_hint():
    _, w, _ = scene()
    t = grid()
    start = Point2(20, 60)
    note = dict(at=list(start), since=96, hops=0)
    m = {"maneuver": {"follow": note}}

    def next_step():
        return continue_lane(m, w, t, Point2(4, 4), start, start, 600, no_danger, [], {})

    assert not next_step()
    vision = MapLayer(
        "visibility", 80, 80, cells=tuple(tuple(2 if (x, y) == (20, 60) else 1 for x in range(80)) for y in range(80))
    )
    w = replace(w, map_layers={"visibility": vision})
    assert next_step() and m["maneuver"]["route"]["hops"] == 1
    assert not next_step()
