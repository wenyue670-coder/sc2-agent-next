"""Bounded economic pursuit fixes a stale point, never enemy/ownership facts."""

import json
from dataclasses import replace

import pytest

from game import GridPos, MapLayer, Placement, Point2
from game.combat import CombatProfile
from game.events import Intent
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_battle_objectives import DEFAULT_GOAL, attacking, decide
from tests.support.repair_fixtures import building, raw, unit


def stalled():
    s = attacking()
    s.variables["_battle"] = {
        "phase": "attack",
        "goal": list(DEFAULT_GOAL),
        "goal_kind": "attack",
        "attack_since": 40,
    }
    return s


WORKER_POINT = Point2(150, 161)


def worker(ref="worker", *, point=WORKER_POINT, type_ref="zerg/drone"):
    return replace(unit(ref, type_ref, owner=1), pos=point, combat=CombatProfile(3.33, 0.2, 0, 0))


def economy(type_ref="zerg/extractor"):
    return replace(
        building("economy", type_ref, owner=1),
        placement=Placement.explicit(GridPos(149, 160), 3),
        combat=CombatProfile(0, 0, 0, 0),
    )


@pytest.mark.parametrize("type_ref", ["zerg/drone", "terran/scv", "protoss/probe"])
def test_front_at_old_goal_approaches_current_worker_instead_of_repeating_stale_point(
    type_ref,
):
    s, enemy = stalled(), worker(type_ref=type_ref)
    result = decide(s, 100, enemies=[enemy], visible=2)
    assert result["_battle_target"] == enemy.pos
    decision = s.variables["_battle"]["decision"]
    assert decision["objective_status"] == "pursue_visible_economy"
    assert not decision["objective_visible_empty"]
    assert decision["knowledge"] == "current" and not result["_battle_withdraw"]
    assert "worker" in s.variables["_battle"]["observed"]
    assert not {"enemy_lost", "unit_lost"}.intersection(s.observed_events)
    json.dumps(s.variables)


@pytest.mark.parametrize("type_ref", ["zerg/extractor", "terran/refinery", "protoss/assimilator"])
def test_current_unarmed_structure_can_be_approached_without_claiming_a_kill(type_ref):
    s, target = stalled(), economy(type_ref)
    result = decide(s, 100, structures=[target], visible=2)
    assert result["_battle_target"] == target.placement.center
    assert s.variables["_battle"]["decision"]["objective_status"] == "pursue_visible_economy"
    assert "economy" in s.variables["_battle"]["observed"]


@pytest.mark.parametrize(
    "case",
    [
        "missing_enemy_weapon",
        "unknown_enemy",
        "flying_worker",
        "nonworker",
        "neutral",
        "own",
        "dead",
        "invalid_point",
        "in_fog",
        "beyond_leash",
        "already_shootable",
        "split_front",
        "not_arrived",
        "weak_front",
        "small_front",
        "missing_own_weapon",
        "damage",
        "armed_near_front",
        "armed_near_target",
        "unknown_near_target",
        "armed_structure",
    ],
)
def test_pursuit_is_not_a_bypass_for_uncertainty_danger_or_arrival(case):
    s, enemy = stalled(), worker()
    front = [soldier(str(i), x=150, y=150) for i in range(12)]
    structures, extra, events, visible = [], [], {}, 2
    if case == "missing_enemy_weapon":
        enemy = replace(enemy, combat=None)
    elif case == "unknown_enemy":
        enemy = replace(enemy, type_ref="unknown/economy")
    elif case == "flying_worker":
        enemy = replace(enemy, combat=CombatProfile(3, 1, 0, 0, flying=True))
    elif case == "nonworker":
        enemy = replace(enemy, type_ref="zerg/zergling")
    elif case in {"neutral", "own"}:
        enemy = replace(enemy, owner=-1 if case == "neutral" else 0)
    elif case == "dead":
        enemy = replace(enemy, hp=0)
    elif case == "invalid_point":
        enemy = replace(enemy, pos=Point2(float("nan"), 161))
    elif case == "in_fog":
        visible = 1
    elif case == "beyond_leash":
        enemy = replace(enemy, pos=Point2(150, 175))
    elif case == "already_shootable":
        front[0] = soldier("0", x=150, y=157)
    elif case == "split_front":
        front = [soldier(str(i), x=100 if i < 6 else 200, y=150) for i in range(12)]
    elif case == "not_arrived":
        front = [soldier(str(i), x=125, y=125) for i in range(12)]
    elif case == "weak_front":
        front = [replace(u, hp=15) for u in front]
    elif case == "small_front":
        front = front[:3]
    elif case == "missing_own_weapon":
        front = [replace(u, combat=None) for u in front]
    elif case == "damage":
        events = {"0": frozenset({"took_damage"})}
    elif case in {"armed_near_front", "armed_near_target", "unknown_near_target"}:
        extra = [soldier("danger", owner=1, x=150, y=150 if case == "armed_near_front" else 180)]
        if case == "unknown_near_target":
            extra = [replace(extra[0], type_ref="unknown/threat", combat=None)]
    elif case == "armed_structure":
        structures = [
            replace(
                economy(),
                type_ref="zerg/spine_crawler",
                combat=CombatProfile(20, 7, 0, 0),
            )
        ]
    result = decide(
        s,
        100,
        enemies=[enemy, *extra],
        structures=structures,
        troops=front,
        unit_events=events,
        visible=visible,
    )
    assert result["_battle_target"] == DEFAULT_GOAL
    assert s.variables["_battle"]["decision"].get("objective_status") != "pursue_visible_economy"


def test_current_target_area_strength_is_checked_not_just_front_local_strength():
    s = stalled()
    enemy = worker()
    defenders = [soldier(f"e{i}", owner=1, x=150, y=180, dps=200) for i in range(6)]
    assert decide(s, 100, enemies=[enemy, *defenders], visible=2)["_battle_target"] == DEFAULT_GOAL


def test_recent_damage_has_a_five_second_quiet_period_before_pursuit():
    s, enemy = stalled(), worker()
    assert (
        decide(
            s,
            100,
            enemies=[enemy],
            visible=2,
            unit_events={"0": frozenset({"took_damage"})},
        )["_battle_target"]
        == DEFAULT_GOAL
    )
    assert decide(s, 104.9, enemies=[enemy], visible=2)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 105, enemies=[enemy], visible=2)["_battle_target"] == enemy.pos


@pytest.mark.parametrize(
    "mode",
    ["regroup", "retreat", "fixed", "targeting_off", "refresh_off", "battle_off"],
)
def test_other_phases_and_experiment_controls_do_not_get_pursuit(mode):
    s = stalled()
    flags = {}
    if mode in {"regroup", "retreat"}:
        s.active_step_id = mode
    elif mode == "fixed":
        s.ir.params["adaptive"] = False
    else:
        flags[
            {
                "targeting_off": "adaptive_targeting",
                "refresh_off": "refresh_objectives",
                "battle_off": "adaptive_battle",
            }[mode]
        ] = False
    decide(s, 100, enemies=[worker()], visible=2, **flags)
    assert s.variables.get("_battle", {}).get("decision", {}).get("objective_status") != "pursue_visible_economy"
    assert "_pursuit" not in s.variables.get("_battle", {})


def test_sticky_target_and_bounded_refresh_prevent_tick_jitter_or_unlimited_chasing():
    s = stalled()
    a, b = worker("a"), worker("b", point=Point2(153, 162))
    assert decide(s, 100, enemies=[a, b], visible=2)["_battle_target"] == a.pos
    moved = replace(a, pos=Point2(150, 165))
    for t in (100.1, 104.9):
        assert decide(s, t, enemies=[b, moved], visible=2)["_battle_target"] == a.pos
    assert decide(s, 105, enemies=[b, moved], visible=2)["_battle_target"] == moved.pos
    escaped = replace(moved, pos=Point2(150, 180))
    front = [soldier(str(i), x=150, y=165) for i in range(12)]
    assert decide(s, 110, enemies=[escaped], troops=front, visible=2)["_battle_target"] == moved.pos
    assert s.variables["_battle"]["_pursuit"]["anchor"] == list(DEFAULT_GOAL)


def test_fog_memory_is_not_a_new_pursuit_target_and_is_not_deleted():
    s = stalled()
    s.variables["_battle"]["observed"] = {
        "worker": {
            "x": 150,
            "y": 161,
            "time": 99,
            "power": 12,
            "type": "zerg/drone",
            "building": False,
            "known_weapon": True,
        }
    }
    assert decide(s, 100, visible=1)["_battle_target"] == DEFAULT_GOAL
    assert "worker" in s.variables["_battle"]["observed"]


def test_home_defence_and_local_disadvantage_still_interrupt_immediately():
    s, enemy = stalled(), worker()
    assert decide(s, 100, enemies=[enemy], visible=2)["_battle_target"] == enemy.pos
    intruders = [soldier(f"h{i}", owner=1, x=5, y=5, dps=100) for i in range(3)]
    assert decide(s, 101, enemies=[enemy, *intruders], visible=2)["_battle_target"] == Point2(0, 0)
    s = stalled()
    powerful_worker = replace(enemy, combat=CombatProfile(10000, 5, 0, 0))
    assert decide(s, 100, enemies=[powerful_worker], visible=2)["_battle_withdraw"]


def test_7014_geometry_shape_updates_actual_target_without_claiming_the_game_is_won():
    # Synthetic reconstruction of recorded geometry, not a fabricated native frame.
    s = stalled()
    old = Point2(142.5, 33.5)
    s.variables["_battle"]["goal"] = list(old)
    front = [soldier(str(i), x=142.5 + (i % 3) * 0.2, y=33.5) for i in range(35)]
    enemies = [
        worker(str(i), point=p)
        for i, p in enumerate([Point2(140.52, 22.62), Point2(141.24, 21.97), Point2(140.11, 21.97)])
    ]
    result = decide(s, 898, troops=front, enemies=enemies, visible=2)
    assert result["_battle_target"] in {e.pos for e in enemies}
    assert result["_battle_target"] != old
    assert set(s.variables["_battle"]["observed"]) == {e.unit_ref for e in enemies}


def test_pipeline_emits_the_current_coordinate_and_keeps_player_units_and_cancel_semantics():
    from tests.core.test_sustain_cycle import feed, pipeline, rally

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    assert p._last_enriched is not None and p.executor is not None and p.pool is not None
    base, goal = p._last_enriched, Point2(160, 160)
    front = [
        replace(u, pos=goal, combat=CombatProfile(10, 5, 10, 5)) if u.unit_ref.startswith("m") else u
        for u in base.units
    ]
    enemy = worker(point=Point2(160, 171))
    world = replace(
        base,
        seq=100,
        tick=100,
        game_time=100,
        units=tuple([*front, enemy]),
        map_layers={"visibility": MapLayer("visibility", 200, 200, default=2)},
    )
    s = p.executor.strategies["main"]
    s.variables["_battle"] = {
        "phase": "attack",
        "goal": list(goal),
        "goal_kind": "attack",
        "attack_since": 10,
    }
    port.clear()
    p.on_raw_state(raw(world))
    # The existing five-second self-edge may refresh on the first tick; the next
    # tick performs its attack action. Do not require a command on the edge itself.
    port.clear()
    p.on_raw_state(raw(replace(world, seq=1001, tick=1001, game_time=100.1)))
    attacks: list[Intent] = [i for i in port.submitted if i.kind == "attack"]
    assert attacks and any(i.target == enemy.pos for i in attacks)
    assert any(u.unit_ref == "worker" for u in p._last_enriched.units)
    # A real player MOVE on one soldier still hands just that unit back.
    front = [
        replace(u, orders=({"ability": "MOVE", "target_point": {"x": 90, "y": 90}},)) if u.unit_ref == "m0" else u
        for u in front
    ]
    remaining: list[Intent] = []
    for t in (101, 106, 107):
        port.clear()
        p.on_raw_state(raw(replace(world, seq=t * 10, tick=t * 10, game_time=t, units=tuple([*front, enemy]))))
        assert "m0" in p.pool.user_leased and s.status == "RUNNING"
        assert all("m0" not in i.unit_refs for i in port.submitted)
        remaining.extend(port.submitted)
    assert any(i.kind == "attack" and i.target == enemy.pos for i in remaining)
    p.executor.signal_event("user_cancel", "main")
    port.clear()
    p.on_raw_state(raw(replace(world, seq=1080, tick=1080, game_time=108)))
    assert s.status == "DONE" and not any(i.kind in {"attack", "move"} for i in port.submitted)


def test_stationary_selected_target_is_not_abandoned_for_another_worker_before_arrival():
    s = stalled()
    a, b = worker("a"), worker("b", point=Point2(153, 162))
    assert decide(s, 100, enemies=[a, b], visible=2)["_battle_target"] == a.pos
    for t in (105, 110):
        assert decide(s, t, enemies=[b, a], visible=2)["_battle_target"] == a.pos
    assert s.variables["_battle"]["_pursuit"]["ref"] == "a"


def test_building_footprint_in_range_is_not_mistaken_for_a_distant_center():
    s, target = stalled(), economy()
    front = [soldier(str(i), x=150, y=154) for i in range(12)]
    assert decide(s, 100, troops=front, structures=[target], visible=2)["_battle_target"] == DEFAULT_GOAL


def test_small_target_movement_keeps_the_same_command_until_it_is_material():
    s, enemy = stalled(), worker()
    assert decide(s, 100, enemies=[enemy], visible=2)["_battle_target"] == enemy.pos
    slightly = replace(enemy, pos=Point2(150, 163))
    assert decide(s, 105, enemies=[slightly], visible=2)["_battle_target"] == enemy.pos
    materially = replace(enemy, pos=Point2(150, 165))
    assert decide(s, 110, enemies=[materially], visible=2)["_battle_target"] == materially.pos


def test_recent_unknown_combat_memory_cannot_be_reinterpreted_as_a_safe_corridor():
    s = stalled()
    s.variables["_battle"]["observed"] = {
        "threat": {
            "x": 150,
            "y": 179,
            "time": 99,
            "power": 30,
            "type": "unknown/threat",
            "building": False,
            "known_weapon": False,
        },
    }
    assert decide(s, 100, enemies=[worker()], visible=1)["_battle_target"] == DEFAULT_GOAL
    assert "threat" in s.variables["_battle"]["observed"]


def test_helper_is_deterministic_and_does_not_edit_world_contacts_or_observed_facts():
    from copy import deepcopy

    from runtime.battle_pursuit import pursue_visible_economy
    from tests.support.repair_fixtures import CATALOG, state

    front = [soldier(str(i), x=150, y=150) for i in range(12)]
    enemy = worker()
    world = state(t=100, units=[*front, enemy])
    observed = {
        "worker": {
            "x": 150,
            "y": 161,
            "time": 100,
            "power": 12,
            "type": "zerg/drone",
            "building": False,
            "known_weapon": True,
        }
    }
    before = deepcopy(observed)
    one: dict[str, object] = {}
    two: dict[str, object] = {}
    result = pursue_visible_economy(one, world, front, DEFAULT_GOAL, DEFAULT_GOAL, observed, CATALOG)
    assert result is not None and result[0] == enemy.pos
    assert result == pursue_visible_economy(two, world, front, DEFAULT_GOAL, DEFAULT_GOAL, observed, CATALOG)
    assert one == two and observed == before
    assert world.units == tuple([*front, enemy]) and world.units[-1].owner == 1
