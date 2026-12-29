"""Static reachable search sites and a finite non-repeating search round."""

import json
from copy import deepcopy
from dataclasses import replace

import pytest

from game import Point2
from runtime.live_tactical import build_live_map_model
from tactical_map import SpatialIndex
from tests.runtime.test_battle_objectives import Landmarks, decide
from tests.runtime.test_visible_economy_pursuit import stalled
from tests.support.repair_fixtures import CATALOG, state


def geometry():
    grid = [[1] * 100 for _ in range(100)]
    for row in grid:
        row[80] = 0
    return {
        "map_size": {"width": 200, "height": 200},
        "pathing_step": 2,
        "pathing": grid,
        "player_start_location": {"x": 20, "y": 20},
        "start_locations": [{"x": 150, "y": 150}],
        "vespene_geysers": [
            {"x": 60, "y": 80},
            {"x": 66, "y": 80},
            {"x": 120, "y": 35},
            {"x": 126, "y": 35},
            {"x": 185, "y": 50},
        ],
    }


def test_real_adapter_publishes_finite_map_wide_reachable_resource_and_grid_sites():
    data = geometry()
    before = deepcopy(data)
    model = build_live_map_model(data)
    assert model is not None
    points = getattr(model, "search_points", ())
    assert 12 < len(points) <= 96
    assert all(0 <= p.x < 160 and 0 <= p.y < 200 and data["pathing"][int(p.y // 2)][int(p.x // 2)] for p in points)
    assert any(p.distance(Point2(63, 80)) < 10 for p in points)
    assert any(p.distance(Point2(123, 35)) < 10 for p in points)
    assert all(any(p.x // 40 == x and p.y // 40 == y for p in points) for x in range(4) for y in range(5))
    tactical = SpatialIndex(state(), model, CATALOG)
    assert tactical.search_points == points
    assert build_live_map_model(data) == model and data == before


@pytest.mark.parametrize("case", ["no_grid", "empty", "ragged", "zero_step", "nan_step", "blocked", "no_start"])
def test_no_static_passability_means_no_invented_search_sites(case):
    data = geometry()
    if case == "no_grid":
        data.pop("pathing")
    elif case == "empty":
        data["pathing"] = []
    elif case == "ragged":
        data["pathing"][0] = [1]
    elif case in ("zero_step", "nan_step"):
        data["pathing_step"] = 0 if case == "zero_step" else float("nan")
    elif case == "blocked":
        data["pathing"] = [[0] * 100 for _ in range(100)]
    else:
        data.pop("player_start_location")
    # The small pure helper also validates malformed geometry before region derivation.
    from runtime.scouting_map import search_points_from_geometry

    assert search_points_from_geometry(data) == ()


class WideMap(Landmarks):
    search_points = tuple(Point2(x, y) for y in (40, 80, 120, 160) for x in (40, 80, 120, 160))


def test_full_round_does_not_forget_earlier_sites_after_ninety_seconds_or_eight_visits():
    s, position = stalled(), Point2(150, 150)
    chosen: list[Point2] = []
    for t in range(100, 1500, 11):
        target = decide(s, t, target=position, visible=2, tactical=WideMap())["_battle_target"]
        if target != position:
            assert all(target.distance(p) > 12 for p in chosen), (
                "a search round must not loop through the same three landmarks"
            )
            chosen.append(target)
            position = target
        if s.variables["_battle"]["decision"].get("objective_status") == "search_exhausted":
            break
    assert len(chosen) > 12
    record = s.variables["_battle"]["_objective"]
    assert len(record["visits"]) <= 8 and len(record["search_attempted"]) <= 100
    assert len(json.dumps(record)) < 20000
    assert not s.variables["_battle"]["decision"]["objective_visible_empty"] or position == chosen[-1]


def test_search_prefers_near_unseen_map_sites_but_visible_enemy_and_home_defence_still_interrupt():
    from tests.runtime.test_adaptive_battle import soldier

    s = stalled()
    decide(s, 100, visible=1, tactical=WideMap())
    chosen = decide(s, 120, visible=1, tactical=WideMap())["_battle_target"]
    assert chosen.distance(Point2(150, 150)) < 45
    enemies = [soldier(f"e{i}", owner=1, x=1, y=1, dps=60) for i in range(4)]
    assert decide(s, 121, target=chosen, enemies=enemies, tactical=WideMap())["_battle_target"] == Point2(0, 0)


def test_map_points_survive_rebinding_without_looking_at_hidden_enemy_positions():
    model = build_live_map_model(geometry())
    assert model is not None
    first = SpatialIndex(state(), model, CATALOG)
    second = SpatialIndex(replace(state(), seq=99), model, CATALOG)
    assert getattr(first, "search_points", ()) and first.search_points == second.search_points


def test_large_round_keeps_the_first_site_after_fifty_other_attempts_and_waits_before_recheck():
    class ManySites(Landmarks):
        search_points = tuple(Point2(x, y) for x in range(30, 191, 20) for y in range(30, 191, 20))

    s, position = stalled(), Point2(150, 150)
    chosen: list[Point2] = []
    for t in range(100, 3000, 11):
        target = decide(s, t, target=position, visible=2, tactical=ManySites())["_battle_target"]
        if target != position:
            assert all(target.distance(p) > 12 for p in chosen)
            chosen.append(target)
            position = target
        if s.variables["_battle"]["decision"].get("objective_status") == "search_exhausted":
            break
    assert len(chosen) > 50
    assert decide(s, t + 89, target=position, visible=2, tactical=ManySites())["_battle_target"] == position
    assert decide(s, t + 90, target=position, visible=2, tactical=ManySites())["_battle_target"] != position
    assert s.variables["_battle"]["_objective"]["search_round"] == 1


def test_unvisited_resource_site_precedes_a_nearer_generic_grid_point():
    class ResourceMap(Landmarks):
        search_points = (Point2(40, 150), Point2(140, 120))
        resource_search_points = (Point2(40, 150),)

    s = stalled()
    decide(s, 100, visible=1, tactical=ResourceMap())
    assert decide(s, 120, visible=1, tactical=ResourceMap())["_battle_target"] == Point2(40, 150)


def test_map_site_probe_is_short_but_partial_vision_stays_unconfirmed():
    from game import MapLayer

    class ProbeMap(Landmarks):
        search_points = (Point2(150, 150), Point2(120, 120))

    cells = [[1] * 200 for _ in range(200)]
    cells[150][150] = 2
    layer = MapLayer("visibility", 200, 200, cells=tuple(tuple(r) for r in cells), default=0)
    s = stalled()
    for t in (100, 102.9):
        assert decide(s, t, visible=layer, tactical=ProbeMap())["_battle_target"] == Point2(150, 150)
    assert decide(s, 103, visible=layer, tactical=ProbeMap())["_battle_target"] != Point2(150, 150)
    d = s.variables["_battle"]["decision"]
    assert d["objective_status"] == "search_unconfirmed" and not d["objective_visible_empty"]


def test_map_resource_pair_is_one_base_site_instead_of_two_geyser_targets():
    from runtime.scouting_map import search_points_from_geometry

    data = geometry()
    data["vespene_geysers"] = [{"x": 98.5, "y": 26.5}, {"x": 109.5, "y": 36.5}]
    points = search_points_from_geometry(data, resources_only=True)
    assert len(points) == 1 and points[0].distance(Point2(104, 31.5)) < 3
    model = build_live_map_model(data)
    assert model is not None and model.resource_search_points == points
    assert SpatialIndex(state(), model, CATALOG).resource_search_points == points
