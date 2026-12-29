"""Visible unknown contact confirmation must preserve uncertainty and safety."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from game.combat import CombatProfile
from game.events import Intent
from tests.runtime.test_adaptive_battle import soldier
from tests.runtime.test_battle_objectives import DEFAULT_GOAL, decide
from tests.runtime.test_visible_economy_pursuit import stalled


def contact(**kwargs):
    return replace(soldier("9011", owner=1, x=150, y=151, **kwargs), type_ref="unknown/changelingmarine")


def test_stalled_point_attack_confirms_the_current_entity_without_reclassifying_it():
    s, enemy = stalled(), contact()
    before = replace(enemy)
    for t in (100, 105, 109):
        assert not decide(s, t, enemies=[enemy], visible=2).get("_battle_focus_ref")
    result = decide(s, 110, enemies=[enemy], visible=2)
    assert result.get("_battle_focus_ref") == enemy.unit_ref
    assert result["_battle_target"] == DEFAULT_GOAL
    record = s.variables["_battle"]
    assert record["observed"][enemy.unit_ref]["power"] > 0
    assert record["decision"]["objective_status"] == "focus_observed_contact"
    assert not record["decision"]["objective_visible_empty"]
    assert enemy == before and "unit_lost" not in s.observed_events
    json.dumps(s.variables)


@pytest.mark.parametrize(
    "case",
    [
        "own",
        "neutral",
        "dead",
        "known",
        "flying",
        "missing_weapon",
        "fog",
        "split",
        "far",
        "small",
        "weak",
        "damage",
        "home",
        "danger",
        "fixed",
        "targeting_off",
        "refresh_off",
    ],
)
def test_contact_confirmation_cannot_bypass_existing_safety(case):
    s, enemy = stalled(), contact()
    troops = [soldier(str(i), x=150, y=150) for i in range(12)]
    kwargs: dict[str, Any] = {}
    extras = []
    visible = 2
    if case in ("own", "neutral"):
        enemy = replace(enemy, owner=0 if case == "own" else -1)
    elif case == "dead":
        enemy = replace(enemy, hp=0)
    elif case == "known":
        enemy = replace(enemy, type_ref="terran/marine")
    elif case == "flying":
        enemy = replace(enemy, combat=CombatProfile(10, 5, 10, 5, flying=True))
    elif case == "missing_weapon":
        enemy = replace(enemy, combat=None)
    elif case == "fog":
        visible = 1
    elif case == "split":
        troops = [replace(u, pos=replace(u.pos, x=100 if i < 6 else 200)) for i, u in enumerate(troops)]
    elif case == "far":
        troops = [replace(u, pos=replace(u.pos, x=140)) for u in troops]
    elif case == "small":
        troops = troops[:3]
    elif case == "weak":
        troops = [replace(u, hp=10) for u in troops]
    elif case == "damage":
        kwargs["unit_events"] = {"0": frozenset({"took_damage"})}
    elif case == "home":
        extras = [soldier(f"h{i}", owner=1, x=1, y=1, dps=60) for i in range(4)]
    elif case == "danger":
        extras = [soldier(f"e{i}", owner=1, x=150, y=152, dps=100) for i in range(30)]
    elif case == "fixed":
        s.ir.params["adaptive"] = False
    elif case == "targeting_off":
        kwargs["adaptive_targeting"] = False
    elif case == "refresh_off":
        kwargs["refresh_objectives"] = False
    for t in (100, 110, 121):
        assert not decide(s, t, troops=troops, enemies=[enemy, *extras], visible=visible, **kwargs).get(
            "_battle_focus_ref"
        )


def test_actual_damage_keeps_the_explicit_engagement_but_no_damage_is_bounded():
    s, enemy = stalled(), contact()
    decide(s, 100, enemies=[enemy], visible=2)
    assert decide(s, 110, enemies=[enemy], visible=2).get("_battle_focus_ref") == "9011"
    hurt = replace(enemy, hp=40)
    assert decide(s, 115, enemies=[hurt], visible=2).get("_battle_focus_ref") == "9011"
    assert decide(s, 134, enemies=[hurt], visible=2).get("_battle_focus_ref") == "9011"
    assert not decide(s, 135, enemies=[hurt], visible=2).get("_battle_focus_ref")
    assert "9011" in s.variables["_battle"]["observed"]
    assert not decide(s, 150, enemies=[hurt], visible=2).get("_battle_focus_ref")
    assert not decide(s, 151, visible=1).get("_battle_focus_ref")


def test_pipeline_submits_tag_focus_instead_of_only_changing_explanation():
    from tests.core.test_sustain_cycle import feed, pipeline, rally
    from tests.support.repair_fixtures import raw, state

    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    s, _ = feed(p, port, 10, 8, pos=rally(p))
    troops = [soldier(f"m{i}", x=160, y=160) for i in range(8)]
    enemy = replace(contact(), pos=replace(DEFAULT_GOAL, x=160, y=161))
    emitted = []
    for t in range(11, 31):
        port.clear()
        p.on_raw_state(raw(state(t=t, units=[*troops, enemy])))
        emitted.extend(port.submitted)
    focuses = [i for i in emitted if i.kind == "focus_fire"]
    assert focuses and all(i.target == "9011" and i.params.get("require_enemy") is True for i in focuses)
    assert s.status == "RUNNING" and not any(i.kind == "stop" for i in emitted)


@pytest.mark.parametrize("enemy,visible", [(True, True), (True, False), (False, True), (None, True)])
def test_native_focus_checks_current_enemy_identity_without_point_or_friendly_fallback(enemy, visible):
    from driver.real_game_port import _make_driver_bot
    from tests.driver.test_supply_placement_guard import driver_fixture

    fake, issued, errors = driver_fixture()
    target = SimpleNamespace(tag=9011, is_enemy=enemy, is_visible=visible)
    fake._target_unit = lambda ref: target if enemy is not None else None
    fake.units[0].attack = lambda unit: ("attack", unit)
    fake.do = issued.append
    bot = type(_make_driver_bot(None, None, fake.catalog, fake.policy))
    intent = Intent(kind="focus_fire", unit_refs=("12",), target="9011", params={"require_enemy": True})
    asyncio.run(bot._apply_intent(fake, intent))
    assert bool(issued) is (enemy is True and visible)
    assert bool(errors) is not (enemy is True and visible)
