"""Independent control arms, sampled navigation, stale contacts and quiet searches."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import MapLayer, Point2
from planning.combined import authorized
from runtime.approach_route import path
from runtime.fire_zones import Zone, corridor, exposure, intersection, observed
from runtime.maneuver import advance, alternative, sweep
from tests.offline.test_campaign import confirm, observe, threats
from tests.offline.test_combined_arms import ask
from tests.offline.test_contact_plans import line
from tests.offline.test_deployment import enemy
from tests.support.repair_fixtures import state


@pytest.mark.parametrize(
    "role,route,mode",
    [("local", "T", "F"), ("steady", "T", "L"), ("tech", "M", "F"), ("tactics", "T", "K"), ("campaign", "M", "K")],
)
def test_only_the_designated_dimension_can_change(role, route, mode):
    c, p, port, m = scene_for(role)
    army = threats("roach", 6)
    observe(p, port, 150, more=army)
    draft = ask(c, role in {"local", "steady"})
    assert (draft["route"], draft["policy"]) == (route, mode)
    plan = confirm(c, draft)["contingency"]
    assert (plan["route"], plan["mode"]) == (route, mode)
    assert len(m.queries) == int(role not in {"local", "steady"})
    assert not confirm(c, draft)["ok"]
    b, _ = observe(p, port, 151, more=army)
    a = b["arsenal"]
    assert (a["route"], a["selected"]) == (route, mode)
    assert bool(a["compared"]) == (role in {"tech", "campaign"})
    b, _ = observe(p, port, 152, more=threats("mutalisk", 5))
    assert b["arsenal"]["route"] == "A"


def scene_for(role):
    from tests.offline.test_command_posture import scene

    c, p, port, m = scene("M K")
    p.config = p.config.model_copy(update={"combined_arms": role})
    return c, p, port, m


@pytest.mark.parametrize("source", ["offline", "invalid", "rules"])
@pytest.mark.parametrize("role", ["tech", "tactics", "campaign"])
def test_no_model_credit_for_fallback(role, source):
    assert authorized(role, source, "M", "F", "T", "L") == ("T", "L")


def grid():
    return SimpleNamespace(
        reachable_search_cells=tuple(Point2(x, y) for x in range(0, 80, 2) for y in range(0, 80, 2)),
        resource_search_points=(Point2(20, 60), Point2(68, 56)),
        search_points=(Point2(62, 14),),
    )


def no_danger(p):
    return 0


def pair():
    return [Zone(Point2(26, 24), 10, True, "tank"), Zone(Point2(26, 36), 10, True, "tank")]


def test_leg_cuts_no_blocked_corners():
    t = grid()
    t.reachable_search_cells = tuple(p for p in t.reachable_search_cells if p.x != 30 or p.y >= 50)
    plan = path(t, Point2(10, 30), Point2(60, 30), [])
    assert plan and any(p.y >= 50 for p in plan)
    t.reachable_search_cells = tuple(p for p in t.reachable_search_cells if p.x != 30)
    assert not path(t, Point2(10, 30), Point2(60, 30), [])
    assert not path(None, Point2(10, 30), Point2(60, 30), [])


@pytest.mark.parametrize("reverse", [True, False])
def test_route_reduces_exposure_in_both_directions(reverse):
    start = Point2(10, 30)
    end = Point2(62, 30)
    if reverse:
        start, end = end, start
    plan = path(grid(), start, end, pair())
    assert len(plan) > 1 and plan[-1] == end
    assert max(exposure(p, pair()) for p in plan) < 1
    assert intersection(Point2(24, 30), pair()) == "crossfire"
    assert not intersection(Point2(24, 30), pair()[:1])
    assert corridor(Point2(10, 30), Point2(62, 30), pair())["ahead"] <= 12


def firing():
    return [replace(enemy(), pos=z.center, unit_ref=str(i) + "e") for i, z in enumerate(pair())]


def test_fog_does_not_supply_target_or_threat():
    hidden = MapLayer("visibility", 80, 80, default=1)
    w = replace(state(t=201, units=firing()), map_layers={"visibility": hidden})
    assert not observed(w, Point2(10, 30), Point2(60, 30))
    exposed = replace(w, map_layers={"visibility": replace(hidden, default=2)})
    assert len(observed(exposed, Point2(10, 30), Point2(60, 30))) == 2


def test_flank_resumes_destination_and_defense_cancels():
    m = {}
    start = Point2(10, 30)
    goal = Point2(60, 30)
    w = state(t=320, units=firing())
    f = line(20)

    def step(t, center, enabled):
        info = {}
        q = advance(
            m,
            replace(w, game_time=t),
            grid(),
            Point2(4, 4),
            center,
            goal,
            f,
            500,
            no_danger,
            info,
            enabled=enabled,
            can_search=False,
        )
        return q, info

    q, info = step(320, start, True)
    assert info["maneuver"] == "flank" and q != goal
    assert step(321, start, False)[0] == goal
    assert not m["maneuver"].get("route")
    q, info = step(330, start, True)
    for t in range(331, 370):
        if info.get("route_event") == "arrived":
            break
        q, info = step(t, q, True)
    assert info.get("route_event") == "arrived" and q == goal


def test_change_lane_excludes_guarded_and_recent_minerals():
    g = grid()
    a, b = g.resource_search_points
    g.resource_search_points = (a, b)
    m = {"maneuver": {"avoid": [(315, list(a))]}}
    assert (
        alternative(m, state(t=320), g, Point2(4, 4), Point2(10, 30), Point2(60, 30), lambda p: 999, 500, pair())
        is None
    )
    result = alternative(m, state(t=320), g, Point2(4, 4), Point2(10, 30), Point2(60, 30), no_danger, 500, pair())
    assert result != a
    assert alternative({}, state(t=320), g, Point2(4, 4), Point2(10, 30), Point2(60, 30), no_danger, 500, pair()) == a


def test_sweep_restarts_only_after_quiet_and_checks_vision():
    center = Point2(12, 10)
    t = grid()
    vision = MapLayer(
        "visibility", 80, 80, cells=tuple(tuple(2 if x < 18 else 1 for x in range(80)) for y in range(80))
    )
    w = replace(state(t=500), map_layers={"visibility": vision})
    info = {"objective_status": "search_exhausted"}
    mem = {}

    def watch(w):
        return sweep(mem, w, t, Point2(4, 4), center, center, line(30), 700, no_danger, info)

    assert not watch(w)
    assert not watch(replace(w, game_time=502, units=(enemy(x=15),)))
    assert not watch(replace(w, game_time=504))
    target = watch(replace(w, game_time=509))
    assert target in t.resource_search_points and info["objective_status"] == "sweep_recheck"
    assert not watch(replace(w, game_time=520, map_layers={}))
    assert not watch(replace(w, game_time=522))
    assert watch(replace(w, game_time=530)) != target


def test_blocked_mineral_causes_lane_switch_then_progress_timeout():
    # A battery at the original objective, with another reachable mine across the ridge.
    t = grid()
    info = {}
    m = {}
    w = state(t=240, units=firing())
    a = Point2(10, 30)
    goal = Point2(26, 30)

    def step(tick, signal):
        return advance(
            m,
            replace(w, game_time=tick),
            t,
            Point2(4, 4),
            a,
            goal,
            line(20),
            700,
            no_danger,
            signal,
            enabled=True,
            can_search=False,
        )

    waypoint = step(240, info)
    assert info["route_event"] == "switch"
    assert info["destination"] == [20, 60] and waypoint != goal
    step(241, {})
    evt = {}
    step(251, evt)
    assert evt["route_event"] == "stuck" and "route" not in m["maneuver"]


def test_no_route_falls_back_without_inventing_points():
    t = grid()
    t.reachable_search_cells = (Point2(2, 2),)
    out = {}
    w = state(t=260, units=firing())
    goal = Point2(26, 30)

    def danger(p):
        return 390

    a = advance(
        {}, w, t, Point2(4, 4), Point2(18, 30), goal, line(20), 400, danger, out, enabled=True, can_search=False
    )
    assert a == goal and out["route_event"] == "no_lane" and out["disengage"]


def test_local_route_and_live_tactics_follow_changed_contacts():
    c, p, port, m = scene_for("tactics")
    observe(p, port, 150, more=threats("roach", 5))
    order = confirm(c, ask(c))["contingency"]
    assert order["route"] == "T" and order["mode"] == "K"
    board, _ = observe(p, port, 232, more=threats("zergling", 8))
    assert board["arsenal"]["route"] == "M" and board["arsenal"]["compared"] is None
    assert board["arsenal"]["selected"] == "K"


def test_retreat_leaves_only_a_single_advance_hint():
    t = grid()
    m = {"attack_since": 200, "phase": "attack"}
    a, goal = Point2(10, 30), Point2(68, 30)
    t.resource_search_points = (Point2(48, 60),)

    def step(tick, here, units, active):
        signal = {}
        w = state(t=tick, units=units)
        q = advance(
            m, w, t, Point2(4, 4), here, goal, line(20), 700, no_danger, signal, enabled=active, can_search=False
        )
        return q, signal

    guards = [replace(u, pos=Point2(u.pos.x + 14, u.pos.y)) for u in firing()]
    _, initial = step(220, Point2(24, 30), guards, True)
    assert initial["hazard"] and initial["maneuver"] == "flank"
    m["phase"] = "retreat"
    assert step(221, a, [], False)[1]["route_event"] == "interrupted"
    m.update(phase="attack", attack_since=265)
    # A repeated approach is routed before any new units come into view.
    q, info = step(265, a, [], True)
    assert info["previous_crossing"] == initial["hazard"]["point"] and "hazard" not in info
    assert not info["pull"] and info["maneuver"] == "switch"
    assert info["destination"] == [48, 60]
    assert "crossing" not in m["maneuver"]
    for tick in range(266, 287):
        q, info = step(tick, q, [], True)
        if info.get("route_event") == "arrived":
            break
    assert info.get("route_event") == "arrived" and q == Point2(48, 60)


@pytest.mark.parametrize("tick,visible", [(301, False), (190, False), (215, True)])
def test_empty_or_expired_cost_cannot_redirect_a_push(tick, visible):
    from runtime.maneuver import previous_lane

    m = {"attack_since": 210, "maneuver": {"crossing": {"at": 200, "point": [30, 30], "retreated": True}}}
    w = replace(state(t=tick), map_layers={"visibility": MapLayer("visibility", 80, 80, default=2 if visible else 1)})
    assert previous_lane(m, w, Point2(4, 30), Point2(70, 30)) is None
    assert "crossing" not in m["maneuver"]


def test_old_cost_is_inert_on_the_same_push_or_a_new_bearing():
    from runtime.maneuver import previous_lane

    m = {"attack_since": 195, "maneuver": {"crossing": {"at": 200, "point": [30, 30], "retreated": True}}}
    w = state(t=245)
    assert previous_lane(m, w, Point2(4, 30), Point2(70, 30)) is None
    m["attack_since"] = 240
    assert previous_lane(m, w, Point2(4, 30), Point2(8, 70)) is None
    assert previous_lane(m, w, Point2(4, 30), Point2(70, 30)) is not None
    assert previous_lane(m, w, Point2(4, 30), Point2(70, 30)) is None


def test_one_tile_ramp_between_sampling_lines_stays_connected():
    import numpy as np

    from runtime.live_tactical import navigation_geometry
    from runtime.scouting_map import search_points_from_geometry
    from tests.driver.test_repair_geometry_sampling import capture

    ground = np.ones((72, 150), dtype=np.uint8)
    ground[:, 64:67] = 0
    ground[31, 64:67] = 1
    geo = capture(ground, None)
    nav = navigation_geometry(geo)
    assert geo["pathing_step"] == 2 and nav["pathing_step"] == 1
    assert max(p.x for p in search_points_from_geometry(geo, coverage_cells=True)) < 64
    cells = search_points_from_geometry(nav, coverage_cells=True)
    t = SimpleNamespace(reachable_search_cells=cells)
    assert Point2(65, 31) in cells and path(t, Point2(20, 30), Point2(135, 30), [])
    ground[31, 64:67] = 0
    closed = navigation_geometry(capture(ground, None))
    assert max(p.x for p in search_points_from_geometry(closed, coverage_cells=True)) < 64


def test_invalid_or_oversized_navigation_mask_falls_back():
    from runtime.live_tactical import navigation_geometry

    for rows in (None, ["1"], ["bad", "010"], ["100", 1]):
        geo = {"map_size": {"height": 2, "width": 3}, "navigation_rows": rows}
        assert navigation_geometry(geo) is geo
    geo = {"map_size": {"height": 257, "width": 256}, "navigation_rows": ["1" * 256] * 257}
    assert navigation_geometry(geo) is geo
