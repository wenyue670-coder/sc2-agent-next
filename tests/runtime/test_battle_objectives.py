"""A long attack must leave an exhausted objective without inventing a kill."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from flow.atoms import EvaluationContext
from game import GridPos, MapLayer, Placement, Point2
from game.events import Intent
from runtime.battle_decisions import battle_parameters
from tests.runtime.test_adaptive_battle import Regions, runtime, soldier
from tests.support.repair_fixtures import CATALOG, building, state

DEFAULT_GOAL = Point2(150, 150)


class Landmarks(Regions):
    regions = {name: None for name in ("main_base", "enemy_base", "enemy_natural", "natural", "choke_0")}

    def region_center(self, name):
        return {
            "main_base": Point2(0, 0),
            "enemy_base": Point2(150, 150),
            "enemy_natural": Point2(110, 140),
            "natural": Point2(30, 30),
            "choke_0": Point2(90, 90),
        }[name]


def decide(
    s,
    t,
    *,
    target=DEFAULT_GOAL,
    visible=None,
    enemies=(),
    structures=(),
    tactical=None,
    troops=None,
    unit_events=None,
    **kwargs,
):
    front = troops if troops is not None else [soldier(str(i), x=target.x, y=target.y) for i in range(12)]
    gs = state(t=t, units=[*front, *enemies], buildings=structures)
    if visible is not None:
        gs = replace(
            gs,
            map_layers={
                "visibility": visible
                if isinstance(visible, MapLayer)
                else MapLayer("visibility", 200, 200, default=visible)
            },
        )
    ctx = EvaluationContext(
        gs,
        groups={"main": [u.unit_ref for u in front]},
        params=s.ir.params,
        catalog=CATALOG,
        tactical=tactical or Landmarks(),
        unit_events=unit_events or {},
    )
    return battle_parameters(s, ctx, **kwargs)


def attacking():
    s = runtime()
    s.active_step_id = "attack"
    return s


def test_visible_empty_arrival_refreshes_target_without_switching_each_frame():
    s = attacking()
    for t in (100, 105, 109):
        assert decide(s, t, visible=2)["_battle_target"] == Point2(150, 150)
    goal = decide(s, 110, visible=2)["_battle_target"]
    assert goal == Point2(110, 140)
    for later_time in (110.1, 111, 115):
        assert decide(s, later_time, visible=2)["_battle_target"] == goal


@pytest.mark.parametrize("visible", [None, 0, 1])
def test_unknown_can_probe_another_landmark_but_never_claims_a_cleared_region(visible):
    s = attacking()
    for t in (100, 110, 119):
        assert decide(s, t, visible=visible)["_battle_target"] == Point2(150, 150)
    assert decide(s, 120, visible=visible)["_battle_target"] == Point2(110, 140)
    decision = s.variables["_battle"]["decision"]
    assert decision["knowledge"] == "unseen"
    assert decision["objective_status"] == "search_unconfirmed"
    assert not decision["objective_visible_empty"]


def test_a_current_enemy_at_the_goal_keeps_the_attack_even_if_its_power_is_zero():
    s = attacking()
    target = replace(building("e", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(148, 148), 5))
    for t in (100, 120, 180):
        assert decide(s, t, visible=2, structures=[target])["_battle_target"].distance(Point2(150, 150)) < 1


def test_disappearing_into_fog_is_not_an_immediate_retarget_or_enemy_death():
    s = attacking()
    enemy = soldier("e", owner=1, x=150, y=150)
    decide(s, 100, enemies=[enemy])
    for t in (101, 110, 119):
        assert decide(s, t)["_battle_target"] == Point2(150, 150)
    assert "e" in s.variables["_battle"]["observed"]
    assert s.variables["_battle"]["decision"]["failed_waves"] == 0


def test_far_or_split_troops_do_not_complete_an_objective_by_centroid_alone():
    s = attacking()
    troops = [soldier(str(i), x=100 if i < 6 else 200, y=150) for i in range(12)]
    for t in (100, 120, 180):
        assert decide(s, t, visible=2, troops=troops)["_battle_target"] == Point2(150, 150)


def test_known_other_enemy_economy_beats_an_unknown_landmark_after_the_old_goal_empties():
    s = attacking()
    expansion = replace(building("e", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(70, 80), 5))
    decide(s, 100)
    decide(s, 101, visible=2, structures=[expansion])
    assert decide(s, 111, visible=2, structures=[expansion])["_battle_target"] == expansion.placement.center


def test_a_failed_search_landmark_times_out_and_does_not_ping_pong_every_tick():
    s = attacking()
    decide(s, 100, visible=2)
    first = decide(s, 110, visible=2)["_battle_target"]
    for t in (120, 140, 149):
        assert decide(s, t, target=Point2(140, 150), visible=2)["_battle_target"] == first
    second = decide(s, 161, target=Point2(140, 150), visible=2)["_battle_target"]
    assert second != first and second != Point2(150, 150)
    assert decide(s, 161.1, target=Point2(140, 150), visible=2)["_battle_target"] == second


def test_missing_landmarks_do_not_invent_an_off_map_search_target():
    s = attacking()
    for t in (100, 120, 180):
        assert decide(s, t, visible=2, tactical=Regions())["_battle_target"] == Point2(150, 150)


def test_visible_home_threat_interrupts_search_immediately():
    s = attacking()
    decide(s, 100, visible=2)
    decide(s, 110, visible=2)
    enemies = [soldier(f"e{i}", owner=1, x=5, y=5, dps=30) for i in range(3)]
    assert decide(s, 111, enemies=enemies)["_battle_target"] == Point2(0, 0)


def test_experiment_can_disable_the_new_objective_policy_for_a_frozen_legacy_control():
    s = attacking()
    for t in (100, 120, 180):
        assert decide(s, t, visible=2, refresh_objectives=False)["_battle_target"] == Point2(150, 150)
    assert "_objective" not in s.variables["_battle"]


def test_fixed_and_targeting_disabled_controls_keep_the_original_goal():
    for mode in ("fixed", "targeting_off"):
        s = attacking()
        if mode == "fixed":
            s.ir.params["adaptive"] = False
        for t in (100, 120, 180):
            result = decide(s, t, visible=2, adaptive_targeting=mode != "targeting_off")
            assert result.get("_battle_target", Point2(150, 150)) == Point2(150, 150)


def test_target_history_is_finite_and_json_serializable():
    s = attacking()
    position = Point2(150, 150)
    for t in range(100, 500, 10):
        result = decide(s, t, target=position, visible=2)
        position = result["_battle_target"]
    record = s.variables["_battle"].get("_objective")
    assert record is not None
    assert len(record["visits"]) <= 8
    assert len(json.dumps(record)) < 5000


def test_recorded_arrival_projection_does_not_remain_locked_for_the_last_two_minutes():
    fixture = json.loads((Path(__file__).parents[1] / "fixtures/stranded_objective.json").read_text("utf-8"))
    s = attacking()
    s.variables["_battle"] = {
        "goal": fixture["target"],
        "goal_kind": "attack",
        "phase": "attack",
        "attack_since": fixture["frames"][0]["t"] - 30,
    }
    changed = False
    for frame in fixture["frames"]:
        troops = [soldier(u["ref"], x=u["pos"][0], y=u["pos"][1], hp=u["hp"]) for u in frame["army_units"]]
        result = decide(s, frame["t"], troops=troops)
        changed |= result["_battle_target"] != Point2(*fixture["target"])
    assert changed, "recorded 52-of54 arrival must not cause an endless old-goal attack"
    assert s.variables["_battle"]["decision"]["knowledge"] == "unseen"


def test_pipeline_emits_a_new_attack_target_instead_of_only_updating_explanation():
    from tests.core.test_sustain_cycle import feed, pipeline, rally

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    s, _ = feed(p, port, 10, 8, pos=rally(p))
    assert s.active_step_id == "attack"
    changed: list[Intent] = []
    for t in range(11, 36):
        s, intents = feed(p, port, t, 8, pos=Point2(160, 160))
        changed.extend(i for i in intents if i.kind == "attack" and i.target.distance(Point2(160, 160)) > 12)
    assert s.status == "RUNNING" and changed
    assert all(i.type_ref == "terran/marine" for i in changed)


def test_objective_history_is_rolled_back_with_the_existing_reload_transaction():
    from copy import deepcopy

    from runtime.reload_snapshot import ReloadSnapshot
    from tests.core.test_sustain_cycle import feed, pipeline, rally

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    for t in range(11, 34):
        feed(p, port, t, 8, pos=Point2(160, 160))
    assert p.executor is not None and p.groups is not None
    before = deepcopy(p.executor.strategies["main"].variables["_battle"]["_objective"])
    assert before["visits"]
    snapshot = ReloadSnapshot.capture(p.groups, p.executor)
    p.executor.strategies["main"].variables["_battle"]["_objective"]["visits"].clear()
    snapshot.restore(p.groups, p.executor)
    assert p.executor.strategies["main"].variables["_battle"]["_objective"] == before


def test_recent_damage_prevents_leaving_a_fight_and_restarts_the_empty_dwell():
    s = attacking()
    decide(s, 100, visible=2)
    assert decide(s, 105, visible=2, unit_events={"0": frozenset({"took_damage"})})["_battle_target"] == DEFAULT_GOAL
    for t in (106, 110, 115):
        assert decide(s, t, visible=2)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 116, visible=2)["_battle_target"] != DEFAULT_GOAL


def test_a_nearby_force_outside_the_goal_circle_still_prevents_search():
    s = attacking()
    enemy = soldier("e", owner=1, x=165, y=150, dps=40)
    for t in (100, 120, 180):
        assert decide(s, t, visible=2, enemies=[enemy])["_battle_target"] == DEFAULT_GOAL


def test_attack_order_engagement_flag_alone_does_not_recreate_the_old_stalemate():
    s = attacking()
    for t in (100, 105):
        decide(s, t, visible=2, unit_events={"0": frozenset({"engaged"})})
    assert decide(s, 110, visible=2, unit_events={"0": frozenset({"engaged"})})["_battle_target"] != DEFAULT_GOAL


def test_new_visibility_does_not_reuse_time_spent_waiting_without_vision():
    s = attacking()
    decide(s, 100)
    assert decide(s, 110, visible=2)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 119, visible=2)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 120, visible=2)["_battle_target"] != DEFAULT_GOAL


def test_a_single_visible_tile_does_not_confirm_the_surrounding_area_empty():
    rows = [[1] * 200 for _ in range(200)]
    rows[150][150] = 2
    layer = MapLayer("visibility", 200, 200, cells=tuple(tuple(row) for row in rows), default=0)
    s = attacking()
    for t in (100, 110, 119):
        assert decide(s, t, visible=layer)["_battle_target"] == DEFAULT_GOAL
    decide(s, 120, visible=layer)
    assert not s.variables["_battle"]["decision"]["objective_visible_empty"]
