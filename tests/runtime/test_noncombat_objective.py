"""Known unarmed air contacts cannot hold an objective forever or erase enemies."""

import json
from dataclasses import replace

import pytest

from game import GridPos, MapLayer, Placement, Point2
from game.combat import CombatProfile
from game.events import Intent
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_battle_objectives import DEFAULT_GOAL, attacking, decide
from tests.support.repair_fixtures import building, raw, unit


def flyer(type_ref="zerg/overlord", *, combat=None):
    return replace(
        unit("flyer", type_ref, owner=1),
        pos=Point2(150, 161),
        combat=combat if combat is not None else CombatProfile(0, 0, 0, 0, flying=True),
    )


@pytest.mark.parametrize("type_ref", ["zerg/overlord", "protoss/observer", "terran/medivac"])
@pytest.mark.parametrize("visible", [None, 2])
def test_current_known_unarmed_flyer_has_a_bounded_nonclearing_dwell(type_ref, visible):
    s = attacking()
    enemy = flyer(type_ref)
    for t in (100, 110, 119):
        assert decide(s, t, visible=visible, enemies=[enemy])["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 120, visible=visible, enemies=[enemy])["_battle_target"] != DEFAULT_GOAL
    decision = s.variables["_battle"]["decision"]
    assert decision["objective_status"] == "search_noncombat"
    assert not decision["objective_visible_empty"]
    assert decision["knowledge"] == "current"
    assert s.variables["_battle"]["observed"]["flyer"]["time"] == 120
    assert not {"enemy_lost", "unit_lost"}.intersection(s.observed_events)
    json.dumps(s.variables)


@pytest.mark.parametrize(
    "case",
    [
        "unknown_profile",
        "unknown_type",
        "ground",
        "worker",
        "flying_worker",
        "air_weapon",
        "ground_weapon",
        "catalog_attacker",
        "caster",
        "building",
    ],
)
def test_uncertain_or_combat_economic_contacts_remain_blocking(case):
    enemy, structures = flyer(), []
    if case == "unknown_profile":
        enemy = replace(enemy, combat=None)
    elif case == "unknown_type":
        enemy = replace(enemy, type_ref="unknown/overseer")
    elif case == "ground":
        enemy = replace(enemy, combat=CombatProfile(0, 0, 0, 0))
    elif case in {"worker", "flying_worker"}:
        enemy = replace(enemy, type_ref="zerg/drone", combat=CombatProfile(0, 0, 0, 0, flying=case == "flying_worker"))
    elif case == "air_weapon":
        enemy = replace(enemy, combat=CombatProfile(0, 0, 5, 5, flying=True))
    elif case == "ground_weapon":
        enemy = replace(enemy, combat=CombatProfile(5, 5, 0, 0, flying=True))
    elif case == "catalog_attacker":
        enemy = replace(enemy, type_ref="protoss/phoenix")
    elif case == "caster":
        enemy = replace(enemy, type_ref="zerg/viper")
    elif case == "building":
        structures = [
            replace(
                building("b", "zerg/hatchery", owner=1),
                placement=Placement.explicit(GridPos(148, 148), 5),
                combat=CombatProfile(0, 0, 0, 0, flying=True),
            )
        ]
    enemy = replace(enemy, pos=DEFAULT_GOAL)
    expected = structures[0].placement.center if structures else DEFAULT_GOAL
    s = attacking()
    for t in (100, 120, 180):
        assert (
            decide(s, t, visible=2, enemies=[] if structures else [enemy], structures=structures)["_battle_target"]
            == expected
        )


@pytest.mark.parametrize("kind", ["worker", "armed", "building"])
def test_mixed_contacts_do_not_let_one_flyer_release_the_whole_objective(kind):
    s = attacking()
    blocker = replace(unit("worker", "zerg/drone", owner=1), pos=DEFAULT_GOAL)
    if kind == "armed":
        blocker = soldier("armed", owner=1, x=150, y=150)
    buildings = (
        [replace(building("b", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(148, 148), 5))]
        if kind == "building"
        else []
    )
    expected = buildings[0].placement.center if buildings else DEFAULT_GOAL
    for t in (100, 120, 180):
        assert (
            decide(s, t, visible=2, enemies=[flyer()] + ([] if buildings else [blocker]), structures=buildings)[
                "_battle_target"
            ]
            == expected
        )


def test_armed_contact_resets_the_noncombat_clock():
    s = attacking()
    decide(s, 100, visible=2, enemies=[flyer()])
    decide(s, 110, visible=2, enemies=[flyer()])
    armed = soldier("armed", owner=1, x=150, y=150)
    assert decide(s, 119, visible=2, enemies=[flyer(), armed])["_battle_target"] == DEFAULT_GOAL
    for t in (120, 139):
        assert decide(s, t, visible=2, enemies=[flyer()])["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 140, visible=2, enemies=[flyer()])["_battle_target"] != DEFAULT_GOAL


def test_recent_damage_restarts_noncombat_observation():
    s = attacking()
    decide(s, 100, visible=2, enemies=[flyer()])
    decide(s, 110, visible=2, enemies=[flyer()], unit_events={"0": frozenset({"took_damage"})})
    for t in (111, 120, 130):
        assert decide(s, t, visible=2, enemies=[flyer()])["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 131, visible=2, enemies=[flyer()])["_battle_target"] != DEFAULT_GOAL


def test_disappearance_into_fog_retains_old_memory_and_unknown_timeout():
    s = attacking()
    decide(s, 100, enemies=[flyer()])
    for t in (101, 110, 120):
        assert decide(s, t, visible=1)["_battle_target"] == DEFAULT_GOAL
        assert "flyer" in s.variables["_battle"]["observed"]
    decide(s, 121, visible=1)
    assert "flyer" not in s.variables["_battle"]["observed"]
    assert decide(s, 140, visible=1)["_battle_target"] == DEFAULT_GOAL
    assert decide(s, 141, visible=1)["_battle_target"] != DEFAULT_GOAL
    assert s.variables["_battle"]["decision"]["objective_status"] == "search_unconfirmed"


def test_split_front_cannot_use_centroid_alone_to_start_noncombat_dwell():
    s = attacking()
    front = [soldier(str(i), x=100 if i < 6 else 200, y=150) for i in range(12)]
    for t in (100, 120, 180):
        assert decide(s, t, troops=front, enemies=[flyer()], visible=2)["_battle_target"] == DEFAULT_GOAL


def test_known_economy_is_preferred_without_dropping_the_flyer():
    s = attacking()
    expansion = replace(building("exp", "zerg/hatchery", owner=1), placement=Placement.explicit(GridPos(70, 80), 5))
    decide(s, 100, visible=2, enemies=[flyer()])
    decide(s, 101, visible=2, enemies=[flyer()], structures=[expansion])
    assert (
        decide(s, 120, visible=2, enemies=[flyer()], structures=[expansion])["_battle_target"]
        == expansion.placement.center
    )
    assert s.variables["_battle"]["decision"]["objective_status"] == "retarget_observed"
    assert set(s.variables["_battle"]["observed"]) == {"flyer", "exp"}


def test_home_defence_still_interrupts_the_noncombat_dwell():
    s = attacking()
    decide(s, 100, visible=2, enemies=[flyer()])
    intruders = [soldier(f"h{i}", owner=1, x=5, y=5, dps=30) for i in range(3)]
    assert decide(s, 110, visible=2, enemies=[flyer(), *intruders])["_battle_target"] == Point2(0, 0)


def test_pipeline_submits_a_changed_target_and_keeps_the_enemy_entity():
    from tests.core.test_sustain_cycle import feed, pipeline, rally

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    assert p._last_enriched is not None and p.executor is not None
    base, goal = p._last_enriched, Point2(160, 160)
    front = [replace(u, pos=goal) if u.unit_ref.startswith("m") else u for u in base.units]
    enemy = replace(flyer(), pos=Point2(160, 171))
    changed: list[Intent] = []
    for t in (100, 110, 119, 120):
        port.clear()
        world = replace(
            base,
            seq=t,
            tick=t,
            game_time=t,
            units=tuple([*front, enemy]),
            map_layers={"visibility": MapLayer("visibility", 200, 200, default=2)},
        )
        p.on_raw_state(raw(world))
        changed.extend(i for i in port.submitted if i.kind == "attack" and i.target.distance(goal) > 12)
    assert changed and all(i.type_ref == "terran/marine" for i in changed)
    assert p.executor.strategies["main"].status == "RUNNING"
    assert p._last_enriched is not None and any(u.unit_ref == "flyer" for u in p._last_enriched.units)
