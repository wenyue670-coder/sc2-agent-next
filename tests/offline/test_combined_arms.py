"""Production and on-field evidence for combined arms, independent of maps."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from game import Point2
from planning.combined import goals, recommend
from runtime.macro import MacroConfig, plan_macro
from runtime.support import escort
from tests.offline.test_campaign import confirm, observe, stop, threats
from tests.offline.test_command_posture import scene
from tests.offline.test_contact_plans import attackers, line
from tests.runtime.test_adaptive_battle import runtime
from tests.support.repair_fixtures import CATALOG, building, state, unit


@pytest.mark.parametrize(
    "counter,seen,expected",
    [
        ("UNKNOWN", [], "B"),
        ("LIGHT", ["zergling"], "M"),
        ("HEAVY", ["roach"], "T"),
        ("UNKNOWN", ["infestor"], "T"),
        ("AIR", ["banshee"], "A"),
    ],
)
def test_selection_uses_observations(counter, seen, expected):
    b = dict(counter=counter, species=seen)
    assert recommend(b) == expected
    assert recommend({**b, "seed": 987, "map": "other"}) == expected
    assert goals("T", 50, 2, counter)["tank"] >= goals("M", 50, 2, counter)["tank"]


def ask(c, local=False):
    return c.post(
        "/api/campaign/arbitrate", params={"prepare": True, "arms": True, "use_model": not local}, json={}
    ).json()


@pytest.mark.parametrize(
    "answer,route,status",
    [
        ("T K", "T", "model"),
        ("m l", "M", "model"),
        ("T K more", "B", "invalid"),
        ("F", "B", "invalid"),
        (RuntimeError(), "B", "offline"),
    ],
)
def test_receipt_including_cancel(answer, route, status):
    c, p, port, m = scene(answer)
    observe(p, port, 140)
    draft = ask(c)
    assert draft["route"] == route and draft["arbitration"] == status
    assert "合成部队" in m.queries[-1]
    assert "目标2/1/3，缺2/1/3，约700矿425气" in m.queries[-1]
    assert not p.latest_state["campaign"]["arsenal"]["active"]
    active = confirm(c, draft)["contingency"]
    assert active["route"] == route and active["until"] - active["since"] == 205
    assert not confirm(c, draft)["ok"]
    assert stop(c, active)["ok"]
    b, _ = observe(p, port, 141)
    assert not b["arsenal"]["active"]


def test_local_preview_rechecks_stealth_and_does_not_call_model():
    c, p, port, model = scene("B F")
    observe(p, port, 150)
    draft = ask(c, True)
    assert not model.queries
    observe(p, port, 151, more=threats("lurker", 1))
    assert not confirm(c, draft)["ok"]
    active = confirm(c, ask(c, True))["contingency"]
    assert active["route"] == "T"
    assert not observe(p, port, 360)[0]["arsenal"]["active"]


def budget(route="T", gas=1000, attached=True, upgrades=(), extra=(), omit=(), leased=(), override=None):
    facts = {
        "cc": "command_center",
        "b1": "barracks",
        "b2": "barracks",
        "fac": "factory",
        "port": "starport",
        "lab": "factory_tech_lab",
        "bio": "barracks_tech_lab",
        "bay": "engineering_bay",
        "dep": "supply_depot",
    }
    bs = [building(k, "terran/" + v) for k, v in facts.items() if k not in omit]
    if attached:
        bs = [
            replace(b, production={"addon_ref": "lab"})
            if b.building_ref == "fac"
            else replace(b, production={"addon_ref": "bio"})
            if b.building_ref == "b1"
            else b
            for b in bs
        ]
    scvs = [unit("w" + str(i), "terran/scv") for i in range(20)]
    gs = state(
        t=320, minerals=2000, gas=gas, cap=120, units=line(17) + scvs, buildings=bs + list(extra), upgrades=upgrades
    )
    a = dict(targets=goals(route, 17, 1, "UNKNOWN"), cooldown={}, tank=0, med=0, route=route, weapons=0, armor=0)
    a.update(override or {})
    cfg = MacroConfig(arsenal=a, unavailable_unit_refs=frozenset(leased), mineral_only=True)
    return plan_macro(gs, CATALOG, cfg)


def types(orders):
    return {o.type_ref for o in orders}


def test_tank_needs_own_lab_and_budget():
    assert "terran/siege_tank" in types(budget())
    assert "terran/siege_tank" not in types(budget(attached=False))
    assert "terran/siege_tank" not in types(budget(leased=["fac"]))
    assert "terran/siege_tank" not in types(budget(omit=["lab"]))
    assert "terran/siege_tank" not in types(budget(gas=95))
    assert "terran/siege_tank" in types(budget(gas=125))
    assert "terran/medivac" not in types(budget(gas=125))
    assert "terran/medivac" in types(budget("M", gas=125))
    assert "terran/siege_tank" not in types(budget("M", gas=125))
    assert "terran/siege_tank" not in types(budget("A"))


def test_orbital_uses_own_building_and_tech_lab_research():
    actions = budget()
    assert any(i.kind == "morph" and i.unit_refs == ("cc",) and i.type_ref == "terran/orbital_command" for i in actions)
    assert any(i.kind == "research" and i.unit_refs == ("bio",) and i.type_ref == "terran/stimpack" for i in actions)
    assert "terran/combat_shield" in types(budget(upgrades=["terran/stimpack"]))
    assert "terran/stimpack" not in types(budget(leased=["bio"]))
    assert "terran/armory" in types(budget(override=dict(weapons=1, armor=1)))
    assert "terran/infantry_weapons_2" not in types(budget(override=dict(weapons=1, armor=1)))
    assert "terran/infantry_weapons_2" in types(
        budget(
            override=dict(weapons=1, armor=1),
            extra=[building("arm", "terran/armory")],
            upgrades=["terran/infantry_weapons_1", "terran/infantry_armor_1"],
        )
    )


def field(energy=90, leased=(), sieged=False):
    front = line(8)
    front[1] = replace(front[1], hp=17)
    med = replace(unit("med", "terran/medivac"), pos=Point2(12, 10), production={"energy": 15})
    tank = replace(unit("tank", "unknown/siegetanksieged" if sieged else "terran/siege_tank"), pos=Point2(9, 10))
    enemies = attackers(4)
    cc = replace(building("oc", "terran/orbital_command"), production={"energy": energy})
    world = state(t=100, units=front + [med, tank] + enemies, buildings=[cc])
    s = runtime()
    s.active_step_id = "attack"
    s.variables["_arsenal"] = dict(now=100, revision=4, stim=True, detection=False)
    p = SimpleNamespace(
        config=SimpleNamespace(macro_enabled=True),
        control=SimpleNamespace(revision=4),
        groups=SimpleNamespace(groups={"g": True}),
        pool=SimpleNamespace(free={"tank": tank, "med": med}, user_leased=set(leased), group_units=lambda gid: front),
    )
    return p, world, s


def test_tank_heal_scan_and_stim():
    p, w, s = field()
    orders = escort(p, w, s, [])
    assert {"escort_siege", "escort_heal", "escort_scan", "escort_stim"} == {o.reason for o in orders}
    assert next(o for o in orders if o.reason == "escort_heal").target == "1"
    assert "1" not in {o.unit_refs[0] for o in orders if o.reason == "escort_stim"}
    assert escort(p, w, s, []) == []


def test_manual_control_and_scan_reserve():
    p, w, s = field(energy=60, leased=("tank", "med", "2"))
    assert not escort(p, w, s, [])
    s.variables["_arsenal"]["detection"] = True
    s.variables.pop("_support")
    assert [i.reason for i in escort(p, w, s, [])] == ["escort_scan"]
    p, w, s = field(energy=49)
    s.variables["_arsenal"]["detection"] = True
    assert not any(i.reason == "escort_scan" for i in escort(p, w, s, []))


def test_sieged_tank_holds_then_moves_when_targets_leave():
    p, w, s = field(sieged=True)
    assert not any("siege" in i.reason for i in escort(p, w, s, []))
    s.variables["_arsenal"]["now"] = 104
    quiet = replace(w, game_time=104, units=tuple(u for u in w.units if u.owner == 0))
    assert any(i.reason == "escort_unsiege" for i in escort(p, quiet, s, []))


def test_shadow_does_not_issue_second_budget():
    orders = budget("T", gas=125, override=dict(compared="M", counter="UNKNOWN"))
    assert any(i.type_ref == "terran/siege_tank" and i.params["arms_delta"] for i in orders)
    assert not any(i.type_ref == "terran/medivac" for i in orders)
    assert not any((i.params or {}).get("arms_delta") for i in budget("B", override=dict(compared="B")))


def test_replan_distinguishes_enemy_and_retains_completed_tech():
    c, p, port, m = scene("M L")
    observe(p, port, 115)
    first = confirm(c, ask(c))["contingency"]
    assert first["route"] == "M"
    b, _ = observe(p, port, 220, more=threats("roach", 6), upgrades=["terran/stimpack"])
    assert b["counter"] == "HEAVY" and b["arsenal"]["stim"]
    m.text = "T K"
    new = confirm(c, ask(c))["contingency"]
    assert "roach" in m.queries[-1]
    assert new["route"] == "T" and new["id"] != first["id"]
    assert not stop(c, first)["ok"]
    b, _ = observe(p, port, 221, more=threats("roach", 5), upgrades=["terran/stimpack"])
    assert b["arsenal"]["route"] == "T" and b["arsenal"]["stim"]


def test_unknown_damage_prompts_scan_without_inventing_enemy_position():
    p, w, s = field(energy=54)
    w = replace(w, units=tuple(u for u in w.units if u.owner == 0))
    assert not any(i.reason == "escort_scan" for i in escort(p, w, s, []))
    s.variables["_arsenal"]["now"] = 101
    damaged = replace(w, game_time=101, units=(replace(w.units[0], hp=11), *w.units[1:]))
    scans = [i for i in escort(p, damaged, s, []) if i.reason == "escort_scan"]
    assert len(scans) == 1 and scans[0].target == w.units[0].pos


def test_blocked_site_rotates_only_after_matching_rejection():
    from core.arsenal import ExpansionSites
    from game.events import Intent

    geo = dict(
        expansion_sites=[[25, 0], [0, 35], [0, 100]],
        mineral_fields=[{"x": x, "y": y + i} for x, y in [(25, 0), (0, 35)] for i in range(5)],
    )
    port = SimpleNamespace(map_geometry=geo, last_apply_errors=[])
    sites = ExpansionSites()
    home = Point2(0, 0)
    current = sites.choose(port, home, 100, None)
    assert current == [25, 0]

    def fail(tag, at, seq):
        port.last_apply_errors.append(
            dict(
                unit_refs=[tag],
                game_time=at,
                error_seq=seq,
                reason="expansion site blocked or unreachable",
                type_ref="terran/command_center",
            )
        )

    sites.sent(Intent("build", unit_refs=("w",), target=Point2(*current)), 100)
    fail("other", 100, 1)
    fail("w", 90, 2)
    assert sites.choose(port, home, 101, current) == current
    fail("w", 101, 3)
    assert sites.choose(port, home, 102, current) == [0, 35]
    sites.sent(Intent("build", unit_refs=("w",), target=Point2(0, 35)), 110)
    fail("w", 110, 4)
    assert sites.choose(port, home, 111, [0, 35]) is None
    assert sites.choose(port, home, 195, None) == [25, 0]


@pytest.mark.parametrize(
    "energy,visible,intel,probe",
    [(100, False, False, True), (99, False, False, False), (150, True, False, False), (160, False, True, False)],
)
def test_public_start_probe_reserves_defensive_scan(energy, visible, intel, probe):
    from game import MapLayer
    from runtime.support import probe_location

    p, w, s = field(energy=energy)
    s.variables["_arsenal"].update(intel=intel)
    layer = MapLayer("visibility", 120, 120, default=2 if visible else 0)
    w = replace(w, units=tuple(u for u in w.units if u.owner == 0), map_layers={"visibility": layer})
    geometry = {
        "player_start_location": {"x": 10, "y": 10},
        "start_locations": [{"x": 10, "y": 10}, {}, {"x": 80, "y": 75}, [190, 60]],
    }
    p.port = SimpleNamespace(map_geometry=geometry)
    probes = [i for i in escort(p, w, s, []) if i.reason == "escort_probe"]
    assert bool(probes) == probe
    if probe:
        assert probes[0].target == Point2(80, 75)
        assert probe_location(geometry, w, {(80, 75): 99}) is None


def test_visible_sieged_tanks_and_disruptor_enter_intel():
    c, p, port, m = scene("T L")
    enemies = [replace(u, type_ref="unknown/siegetanksieged") for u in threats("tank", 2)]
    enemies.append(replace(threats("roach", 1)[0], unit_ref="d", type_ref="protoss/disruptor"))
    b, _ = observe(p, port, 170, more=enemies)
    assert b["counter"] == "HEAVY"
    ask(c)
    assert "siege_tank_sieged" in m.queries[-1] and "disruptor" in m.queries[-1]


def test_upgrades_get_a_turn_after_support_is_fielded():
    ready = dict(med=1, tank=1, research_window=True)
    assert "terran/stimpack" in types(budget(gas=125, override=ready))
    assert "terran/siege_tank" not in types(budget(gas=125, override=ready))
    assert "terran/stimpack" not in types(budget(gas=125, override={**ready, "danger": True}))


def test_missing_factory_addon_recovers_only_after_grace_period():
    assert "terran/factory" not in types(budget(omit=["lab"], attached=False))
    recovery = dict(cooldown={"arms_alternate_host": 315})
    extra = budget(omit=["lab"], attached=False, override=recovery)
    assert "terran/factory" in types(extra)
    two = budget(omit=["lab"], attached=False, extra=[building("backup", "terran/factory")], override=recovery)
    assert "terran/factory" not in types(two)
    assert next(i.unit_refs for i in two if i.type_ref == "terran/factory_tech_lab") == ("backup",)
    assert "terran/siege_tank" not in types(two)
