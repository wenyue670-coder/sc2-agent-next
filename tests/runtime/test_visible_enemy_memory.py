"""Current visibility invalidates an old position, never invents an enemy death."""

from copy import deepcopy
from dataclasses import replace

import pytest

from game import GridPos, MapLayer, Placement, Point2
from game.events import Intent
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_battle_objectives import DEFAULT_GOAL, attacking, decide
from tests.support.repair_fixtures import building, unit


def enemy(type_ref="zerg/overlord"):
    return replace(unit("e", type_ref, owner=1), pos=DEFAULT_GOAL)


@pytest.mark.parametrize("type_ref", ["zerg/overlord", "zerg/drone", "zerg/zergling"])
def test_visible_absence_releases_stale_presence_and_combat_power(type_ref):
    s = attacking()
    decide(s, 100, visible=2, enemies=[enemy(type_ref)])
    assert "e" in s.variables["_battle"]["observed"]
    result = decide(s, 101, visible=2)
    assert "e" not in s.variables["_battle"]["observed"]
    assert result["_battle_target"] == DEFAULT_GOAL
    for t in (105, 110):
        assert decide(s, t, visible=2)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 111, visible=2)["_battle_target"] != DEFAULT_GOAL
    assert s.variables["_battle"]["decision"]["knowledge"] == "unseen"
    assert "enemy_lost" not in s.observed_events and "unit_lost" not in s.observed_events


def test_visible_missing_building_does_not_remain_a_phantom_objective():
    s = attacking()
    b = replace(building("e", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(148, 148), 5))
    decide(s, 100, visible=2, structures=[b])
    decide(s, 101, visible=2)
    assert "e" not in s.variables["_battle"]["observed"]
    assert decide(s, 111, visible=2)["_battle_target"].distance(b.placement.center) > 12


@pytest.mark.parametrize("visible", [None, 0, 1])
def test_absence_in_unknown_or_fog_preserves_the_existing_memory_and_timeout(visible):
    s = attacking()
    decide(s, 100, enemies=[enemy()])
    for t in (101, 110, 119, 120):
        assert decide(s, t, visible=visible)["_battle_target"] == DEFAULT_GOAL
        assert "e" in s.variables["_battle"]["observed"]
    decide(s, 121, visible=visible)
    assert "e" not in s.variables["_battle"]["observed"]
    assert decide(s, 140, visible=visible)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 141, visible=visible)["_battle_target"] != DEFAULT_GOAL
    assert s.variables["_battle"]["decision"]["objective_status"] == "search_unconfirmed"


@pytest.mark.parametrize("type_ref", ["zerg/overlord", "zerg/drone", "zerg/zergling"])
def test_current_enemy_identity_always_survives_visibility_reconciliation(type_ref):
    s = attacking()
    u = enemy(type_ref)
    for t in (100, 101, 110, 130):
        assert decide(s, t, visible=2, enemies=[u])["_battle_target"] == DEFAULT_GOAL
        assert s.variables["_battle"]["observed"]["e"]["time"] == t


def test_current_building_with_unresolved_position_does_not_disappear():
    s = attacking()
    b = replace(building("e", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(148, 148), 5))
    decide(s, 100, visible=2, structures=[b])
    unresolved = replace(b, placement=Placement("region", ref="unresolved"))
    decide(s, 101, visible=2, structures=[unresolved])
    assert "e" in s.variables["_battle"]["observed"]


def test_currently_seen_movement_replaces_the_old_position_instead_of_dropping_identity():
    s = attacking()
    decide(s, 100, visible=2, enemies=[enemy()])
    moved = replace(enemy(), pos=Point2(185, 185))
    decide(s, 101, visible=2, enemies=[moved])
    assert s.variables["_battle"]["observed"]["e"]["x"] == 185
    assert decide(s, 111, visible=2, enemies=[moved])["_battle_target"] != DEFAULT_GOAL
    assert "e" in s.variables["_battle"]["observed"]


def test_one_visible_pixel_does_not_disprove_a_remembered_position():
    rows = [[1] * 200 for _ in range(200)]
    rows[150][150] = 2
    layer = MapLayer("visibility", 200, 200, cells=tuple(tuple(r) for r in rows))
    s = attacking()
    decide(s, 100, enemies=[enemy()])
    decide(s, 101, visible=layer)
    assert "e" in s.variables["_battle"]["observed"]


def test_visibility_is_checked_at_the_old_position_not_the_army_or_new_goal():
    s = attacking()
    distant = replace(enemy(), pos=Point2(110, 140))
    decide(s, 100, enemies=[enemy(), replace(distant, unit_ref="distant")])
    rows = [[2] * 200 for _ in range(200)]
    rows[140][110] = 1
    layer = MapLayer("visibility", 200, 200, cells=tuple(tuple(r) for r in rows))
    decide(s, 101, visible=layer)
    assert "e" not in s.variables["_battle"]["observed"]
    assert "distant" in s.variables["_battle"]["observed"]


@pytest.mark.parametrize("old_pos", [Point2(3, 3), Point2(198, 198), Point2(float("nan"), 150)])
def test_outside_layer_default_or_invalid_coordinates_are_not_visibility_evidence(old_pos):
    s = attacking()
    decide(s, 100, enemies=[enemy()])
    record = s.variables["_battle"]["observed"]["e"]
    record.update(x=old_pos.x, y=old_pos.y)
    decide(s, 101, visible=MapLayer("visibility", 200, 200, default=2))
    assert "e" in s.variables["_battle"]["observed"]


@pytest.mark.parametrize("owner", [0, -1])
def test_current_nonhostile_building_fact_overrides_hostile_memory_even_in_fog(owner):
    s = attacking()
    b = replace(building("e", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(148, 148), 5))
    decide(s, 100, structures=[b])
    decide(s, 101, visible=1, structures=[replace(b, owner=owner)])
    assert "e" not in s.variables["_battle"]["observed"]


def test_recent_damage_restarts_confirmation_after_visible_memory_is_removed():
    s = attacking()
    decide(s, 100, visible=2, enemies=[enemy()])
    decide(s, 101, visible=2)
    assert "e" not in s.variables["_battle"]["observed"]
    decide(s, 105, visible=2, unit_events={"0": frozenset({"took_damage"})})
    for t in (106, 111, 115):
        assert decide(s, t, visible=2)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 116, visible=2)["_battle_target"] != DEFAULT_GOAL


def test_real_current_home_threat_still_interrupts_the_old_goal():
    s = attacking()
    decide(s, 100, visible=2, enemies=[enemy()])
    intruders = [soldier(f"h{i}", owner=1, x=5, y=5, dps=30) for i in range(3)]
    assert decide(s, 101, visible=2, enemies=intruders)["_battle_target"] == Point2(0, 0)
    assert "e" not in s.variables["_battle"]["observed"]
    assert {f"h{i}" for i in range(3)} <= s.variables["_battle"]["observed"].keys()


def test_reconciled_memory_uses_the_existing_reload_rollback():
    from runtime.reload_snapshot import ReloadSnapshot
    from tests.core.test_sustain_cycle import feed, pipeline, rally
    from tests.support.repair_fixtures import raw

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    feed(p, port, 11, 8, pos=Point2(160, 160))
    assert p._last_enriched is not None and p.executor is not None and p.groups is not None
    base = p._last_enriched
    hostile = replace(enemy(), pos=Point2(160, 160))
    seen = replace(
        base,
        seq=12,
        tick=12,
        game_time=12,
        units=(*base.units, hostile),
        map_layers={"visibility": MapLayer("visibility", 200, 200, default=2)},
    )
    p.on_raw_state(raw(seen))
    s = p.executor.strategies["main"]
    before = deepcopy(s.variables["_battle"])
    snapshot = ReloadSnapshot.capture(p.groups, p.executor)
    changed: list[Intent] = []
    for t in range(13, 26):
        port.clear()
        p.on_raw_state(raw(replace(seen, seq=t, tick=t, game_time=t, units=base.units)))
        changed.extend(i for i in port.submitted if i.kind == "attack" and i.target.distance(Point2(160, 160)) > 12)
    assert "e" not in s.variables["_battle"]["observed"] and changed
    assert s.status == "RUNNING"
    snapshot.restore(p.groups, p.executor)
    assert p.executor.strategies["main"].variables["_battle"] == before
