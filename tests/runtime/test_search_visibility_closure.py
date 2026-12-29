"""Disproved coordinates cannot be immortal enemies; coverage needs actual vision."""

import json
from dataclasses import replace
from typing import Any

import pytest

from game import MapLayer, Point2
from runtime.live_tactical import build_live_map_model
from tactical_map import SpatialIndex
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_battle_objectives import DEFAULT_GOAL, Landmarks, decide
from tests.runtime.test_contact_focus import contact
from tests.runtime.test_search_coverage import geometry
from tests.runtime.test_visible_economy_pursuit import stalled
from tests.support.repair_fixtures import CATALOG, state


def vision(*, hole=None, old_visible=True):
    rows = [[1] * 200 for _ in range(200)]
    rows[150][150] = 2
    if old_visible:
        rows[151][150] = 2
    if hole:
        x, y = hole
        for b in range(y, y + 8):
            for a in range(x, x + 8):
                rows[b][a] = 0
    return MapLayer("visibility", 200, 200, cells=tuple(tuple(r) for r in rows), default=0)


def test_disproved_old_position_does_not_block_for_twenty_seconds_or_erase_enemy():
    s = stalled()
    decide(s, 100, enemies=[contact()], visible=vision())
    for t in (101, 104, 105):
        assert decide(s, t, visible=vision())["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 106, visible=vision())["_battle_target"] != DEFAULT_GOAL
    memory = s.variables["_battle"]
    assert memory["observed"]["9011"]["position_disconfirmed"] is True
    assert memory["observed"]["9011"]["power"] > 0 and memory["observed"]["9011"]["type"] == "unknown/changelingmarine"
    assert memory["decision"]["local_enemy_power"] > 0
    assert not memory["decision"]["objective_visible_empty"]
    assert "unit_lost" not in s.observed_events
    json.dumps(memory)


@pytest.mark.parametrize("case", ["in_fog", "still_current", "danger", "weak", "damage", "home", "disabled"])
def test_disconfirmed_search_is_not_a_bypass_for_real_or_uncertain_danger(case):
    s = stalled()
    enemy = contact()
    decide(s, 100, enemies=[enemy], visible=vision())
    kwargs: dict[str, Any] = {}
    extras = []
    front = [soldier(str(i), x=150, y=150) for i in range(12)]
    if case == "danger":
        extras = [soldier(f"e{i}", owner=1, x=151, y=150, dps=100) for i in range(25)]
    if case == "weak":
        front = [replace(u, hp=10) for u in front]
    if case == "damage":
        kwargs["unit_events"] = {"0": frozenset({"took_damage"})}
    if case == "home":
        extras = [soldier(f"h{i}", owner=1, x=1, y=1, dps=60) for i in range(4)]
    if case == "disabled":
        kwargs["adaptive_targeting"] = False
    for t in (101, 106, 110):
        result = decide(
            s,
            t,
            visible=vision(old_visible=case != "in_fog"),
            enemies=([enemy] if case == "still_current" else []) + extras,
            troops=front,
            **kwargs,
        )
        assert result["_battle_target"] == (Point2(0, 0) if case == "home" else DEFAULT_GOAL)


def test_current_reobservation_restores_position_support_and_does_not_get_ignored():
    s = stalled()
    enemy = contact()
    decide(s, 100, enemies=[enemy], visible=vision())
    decide(s, 101, visible=vision())
    assert s.variables["_battle"]["observed"]["9011"].get("position_disconfirmed") is True
    decide(s, 103, enemies=[enemy], visible=vision())
    assert not s.variables["_battle"]["observed"]["9011"].get("position_disconfirmed", False)
    assert decide(s, 108, enemies=[enemy], visible=vision())["_battle_target"] == DEFAULT_GOAL


class CoverageMap(Landmarks):
    search_points: tuple[Point2, ...] = (DEFAULT_GOAL, Point2(40, 150))
    resource_search_points: tuple[Point2, ...] = (Point2(40, 150),)
    reachable_search_cells = tuple(Point2(x, y) for x in range(120, 181, 2) for y in range(120, 181, 2))


def test_unrevealed_nearby_patch_is_checked_before_leaving_for_a_distant_resource_site():
    s = stalled()
    layer = vision(hole=(156, 152))
    decide(s, 100, visible=layer, tactical=CoverageMap())
    result = decide(s, 103, visible=layer, tactical=CoverageMap())
    p = result["_battle_target"]
    assert 156 <= p.x < 164 and 152 <= p.y < 160
    assert s.variables["_battle"]["decision"]["objective_status"] == "search_unseen"
    assert s.variables["_battle"]["decision"]["coverage_unseen"] > 0
    assert not s.variables["_battle"]["decision"]["objective_visible_empty"]


def test_attempted_radius_is_not_a_substitute_for_revealing_a_fog_patch():
    s = stalled()
    s.variables["_battle"]["_objective"] = {"search_attempted": [[160, 156]]}
    decide(s, 100, visible=vision(hole=(156, 152)), tactical=CoverageMap())
    p = decide(s, 103, visible=vision(hole=(156, 152)), tactical=CoverageMap())["_battle_target"]
    assert p.distance(Point2(160, 156)) < 6


def test_explored_fog_does_not_masquerade_as_never_seen_or_currently_clear():
    s = stalled()
    decide(s, 100, visible=vision(), tactical=CoverageMap())
    decide(s, 103, visible=vision(), tactical=CoverageMap())
    d = s.variables["_battle"]["decision"]
    assert d["coverage_unseen"] == 0 and not d["objective_visible_empty"]
    assert d["objective_status"] != "search_unseen"


def test_real_adapter_exposes_only_reachable_static_cells_and_keeps_inputs_read_only():
    g = geometry()
    model = build_live_map_model(g)
    assert model is not None
    cells = getattr(model, "reachable_search_cells", ())
    assert len(cells) > len(model.search_points)
    assert all(p.x < 160 and g["pathing"][int(p.y // 2)][int(p.x // 2)] for p in cells)
    index = SpatialIndex(state(), model, CATALOG)
    assert index.reachable_search_cells == cells


def test_a_new_fog_hole_can_be_selected_even_after_static_round_exhaustion():
    s = stalled()
    s.variables["_battle"]["_objective"] = {
        "search_attempted": [list(p) for p in CoverageMap.search_points],
        "exhausted_at": 99,
    }
    decide(s, 100, visible=vision(hole=(156, 152)), tactical=CoverageMap())
    assert decide(s, 103, visible=vision(hole=(156, 152)), tactical=CoverageMap())["_battle_target"] != DEFAULT_GOAL


def test_a_coverage_probe_does_not_finish_before_its_own_tile_is_visible():
    s = stalled()
    goal = [160, 156]
    s.variables["_battle"].update(goal=goal, _objective={"coverage_target": goal, "probe_target": goal})
    for t in (100, 103, 119):
        assert decide(s, t, target=Point2(*goal), visible=vision(hole=(156, 152)), tactical=CoverageMap())[
            "_battle_target"
        ] == Point2(*goal)


def test_failed_patch_is_deferred_not_cleared_and_its_cooldown_is_not_renewed_forever():
    class BlockedMap(CoverageMap):
        search_points = (Point2(160, 156),)
        resource_search_points = ()

    s = stalled()
    key = [160, 156]
    s.variables["_battle"].update(
        goal=key,
        _objective={
            "coverage_target": key,
            "probe_target": key,
            "search_attempted": [[110, 140], [90, 90], [30, 30], [150, 150], key],
        },
    )
    layer = vision(hole=(156, 152))
    for t in (100, 141, 142, 200):
        decide(s, t, target=Point2(*key), visible=layer, tactical=BlockedMap())
    record = s.variables["_battle"]["_objective"]
    assert record["deferred_patches"] == [{"point": key, "time": 141}]
    assert s.variables["_battle"]["decision"]["objective_status"] == "search_deferred"
    assert s.variables["_battle"]["decision"]["coverage_unseen"] > 0
    decide(s, 201, target=Point2(*key), visible=layer, tactical=BlockedMap())
    assert s.variables["_battle"]["decision"]["objective_status"] == "search_unseen"
