"""Witness long-horizon plans using actual API, game clock and automatic spending path."""

from dataclasses import replace

import pytest

from core.campaign import expansion_site
from game import GridPos, Placement, Point2
from planning.campaign import LIFETIME, UPGRADES, parse
from tests.core.test_sustain_cycle import feed
from tests.offline.test_command_posture import scene
from tests.support.repair_fixtures import building, raw, state, unit


def ask(c):
    return c.post("/api/campaign/preview", json={}).json()


def confirm(c, preview):
    return c.post("/api/campaign/apply", json={"ticket": preview["ticket"]}).json()


def stop(c, plan):
    return c.post("/api/campaign/cancel", json={"ticket": plan["id"]}).json()


@pytest.mark.parametrize(
    "bad",
    ["", None, "PLATING EXPAND ECON", "WEAPONS HOLD AIR", "HOLD HOLD FOG", "PIERCE HOLD FOG extra", RuntimeError()],
)
def test_fail_closed_without_evidence_or_approved_site(bad):
    c, p, port, model = scene(bad)
    assert not ask(c)["ok"]
    assert not p.latest_state["campaign"]["plan"]
    assert not port.submitted


def test_approval_is_scoped_once_and_keep_does_not_extend():
    c, p, port, model = scene("WEAPONS HOLD FOG")
    assert c.post("/api/campaign/preview", headers={"X-SC2-Session": "another"}, json={}).status_code >= 400
    first = ask(c)
    assert not port.submitted and p.control.session_id not in model.queries[0]
    assert c.post("/api/campaign/apply", json={"ticket": first["ticket"], "route": "PLATING"}).status_code == 422
    d = ask(c)
    assert not confirm(c, first)["ok"]
    plan = confirm(c, d)["plan"]
    assert plan["until"] == 125 + LIFETIME and not confirm(c, d)["ok"]
    assert not port.submitted
    _, intents = feed(p, port, 135, 6)
    assert any(i.reason == "campaign_bay" for i in intents)
    model.text = "KEEP"
    assert ask(c)["status"] == "keep"
    assert p.latest_state["campaign"]["plan"] == plan
    model.text = "PLATING HOLD ECON"
    replacement = confirm(c, ask(c))["plan"]
    assert replacement["id"] != plan["id"]
    assert not stop(c, plan)["ok"]
    assert stop(c, replacement)["ok"]
    assert not p.latest_state["campaign"]["plan"]


def test_expired_or_obsolete_cannot_spend():
    c, p, port, _ = scene("PIERCE HOLD ARMY")
    draft = ask(c)
    feed(p, port, 180, 6)
    assert not confirm(c, draft)["ok"]
    plan = confirm(c, ask(c))["plan"]
    _, intents = feed(p, port, plan["until"], 6)
    assert not any(i.reason.startswith("campaign") for i in intents)
    assert not p.latest_state["campaign"]["plan"]
    draft = ask(c)
    p.runtime_handler({"op": "set_macro", "enabled": False})
    assert not confirm(c, draft)["ok"]
    feed(p, port, 450, 6)
    assert not ask(c)["ok"]


GEOMETRY = {
    "expansion_sites": [[12, 12], [26, 40], [35, 12], [120, 160]],
    "mineral_fields": [dict(x=x, y=14) for x in range(37, 45)],
}


def observe(p, port, t, *, minerals=800, gas=0, more=(), army=7, extra=(), upgrades=()):
    workers = [
        replace(
            unit(f"w{i}", "terran/scv", orders=({"ability": "HARVEST_GATHER", "target_tag": "patch"},)),
            pos=Point2(15, 14),
        )
        for i in range(20)
    ]
    marines = [replace(unit(f"m{i}"), pos=Point2(13, 11)) for i in range(army)]
    neutral = [
        replace(unit(ref, "neutral/mineral_field", owner=-1), pos=Point2(x, 14))
        for ref, x in (("patch", 15), ("natural", 38), ("natural2", 39))
    ]
    geyser = replace(unit("geyser", "neutral/vespene_geyser", owner=-1), pos=Point2(17, 11))
    port.clear()
    port.map_geometry.update(GEOMETRY)
    gs = state(
        t=t,
        minerals=minerals,
        gas=gas,
        used=20 + army,
        cap=60,
        units=[*workers, *marines, *neutral, geyser, *more],
        buildings=[
            building("cc", "terran/command_center"),
            building("dep", "terran/supply_depot"),
            building("b1", "terran/barracks"),
            building("b2", "terran/barracks"),
            *extra,
        ],
        upgrades=upgrades,
    )
    p.on_raw_state(raw(gs))
    return p.latest_state["campaign"], list(port.submitted)


def natural(progress=1):
    return replace(
        building("two", "terran/command_center", progress=progress), placement=Placement.explicit(GridPos(33, 10), 5)
    )


def threats(name, count, x=90):
    return [replace(unit("enemy" + str(i), "zerg/" + name, owner=1), pos=Point2(x, 12 + i)) for i in range(count)]


def test_site_requires_minerals_and_sc2_anchor():
    assert expansion_site(None, Point2(10, 10)) is None
    assert expansion_site({**GEOMETRY, "mineral_fields": []}, Point2(12, 12)) is None
    assert expansion_site(GEOMETRY, Point2(12, 12)) == [35, 12]


def test_defense_and_composition_memory_revalidate_pending():
    c, p, port, _ = scene("WEAPONS HOLD FOG")
    preview = ask(c)
    b, _ = observe(p, port, 132, more=threats("roach", 3))
    assert b["counter"] == "HEAVY" and not confirm(c, preview)["ok"]
    assert parse("PIERCE HOLD HEAVY", b)
    b, _ = observe(p, port, 140, more=threats("mutalisk", 1))
    assert b["counter"] == "AIR" and not parse("PIERCE HOLD HEAVY", b)
    b, _ = observe(p, port, 151)
    assert b["sightings"]["AIR"]["age"] == 11
    b, _ = observe(p, port, 220, more=threats("zergling", 5))
    assert b["counter"] == "LIGHT" and not parse("PLATING HOLD AIR", b)
    b, _ = observe(p, port, 310)
    assert b["counter"] == "UNKNOWN"
    confirm(c, ask(c))
    b, commands = observe(p, port, 312, more=threats("roach", 4, 18))
    assert not b["available"] and b["plan"] and "警戒" in b["progress"]
    assert not any(i.reason.startswith("campaign") for i in commands)
    assert not observe(p, port, 325)[0]["available"]


def test_expansion_reserve_walking_builder_no_third_and_only_shift_after_ready():
    c, p, port, _ = scene("WEAPONS EXPAND ECON")
    b, _ = observe(p, port, 130)
    assert b["expandable"]
    confirm(c, ask(c))
    for t, resources, size in [(132, 549, 8), (135, 800, 5)]:
        _, orders = observe(p, port, t, minerals=resources, army=size)
        assert not any(i.reason == "campaign_expand" for i in orders)
    _, orders = observe(p, port, 140)
    build = next(i for i in orders if i.reason == "campaign_expand")
    assert build.target == Point2(35, 12)
    assert len({ref for i in orders for ref in i.unit_refs if ref.startswith("w")}) == sum(
        ref.startswith("w") for i in orders for ref in i.unit_refs
    )
    _, orders = observe(p, port, 141)
    assert not any(i.reason == "campaign_expand" for i in orders)
    _, orders = observe(p, port, 182, extra=[natural(0.5)])
    assert not any(i.reason in {"campaign_expand", "campaign_shift", "campaign_worker"} for i in orders)
    b, orders = observe(p, port, 251, extra=[natural()])
    assert b["bases"] == 2 and b["second"]
    assert len([i for i in orders if i.reason == "campaign_shift" and i.target.startswith("natural")]) >= 1
    assert any(i.reason == "campaign_worker" and i.unit_refs == ("two",) for i in orders)
    _, orders = observe(p, port, 270)
    assert not any(i.reason == "campaign_expand" for i in orders)


@pytest.mark.parametrize("route", ["WEAPONS", "PLATING", "PIERCE"])
def test_tech_order_must_be_affordable_and_uses_completed_bay_once(route):
    c, p, port, _ = scene(f"{route} HOLD ECON")
    assert confirm(c, ask(c))["ok"]
    bay = building("bay", "terran/engineering_bay")
    for t, gas, lab in [
        (300, 99, bay),
        (305, 120, replace(bay, progress=0.9)),
        (310, 120, replace(bay, production={"queue": ("research",)})),
    ]:
        _, intents = observe(p, port, t, gas=gas, extra=[lab])
        assert not any(i.reason == "campaign_upgrade" for i in intents)
    _, intents = observe(p, port, 315, gas=125, extra=[bay])
    assert [(i.unit_refs, i.type_ref) for i in intents if i.reason == "campaign_upgrade"] == [
        (("bay",), UPGRADES[route])
    ]
    b, intents = observe(p, port, 342, gas=155, extra=[bay], upgrades=[UPGRADES[route]])
    assert "已完成" in b["progress"]
    assert not any(i.reason == "campaign_upgrade" for i in intents)


def test_corroborating_reports_keep_receipt_but_new_threat_invalidates():
    c, p, port, m = scene("PLATING HOLD LIGHT")
    b, _ = observe(p, port, 128, more=threats("zergling", 1))
    assert b["counter"] == "UNKNOWN"
    draft = ask(c)
    b, _ = observe(p, port, 135, more=threats("zergling", 9))
    assert b["counter"] == "LIGHT"
    adopted = confirm(c, draft)
    assert adopted["ok"]
    assert ask(c)["status"] == "keep"
    assert p.latest_state["campaign"]["plan"] == adopted["plan"]
    m.text = "WEAPONS HOLD LIGHT"
    draft = ask(c)
    observe(p, port, 139, more=threats("roach", 6))
    assert not confirm(c, draft)["ok"]


def test_expansion_opportunity_and_research_in_model_prompt():
    c, p, port, m = scene("WEAPONS EXPAND ECON")
    b, _ = observe(p, port, 130, minerals=545)
    assert not b["spare"]
    b, _ = observe(p, port, 135, extra=[building("bay", "terran/engineering_bay", queue=("RESEARCH",))])
    assert b["spare"] and b["researching"]
    assert ask(c)["ok"]
    assert "正在研究" in m.queries[-1] and "扩张预留" in m.queries[-1]


def test_rebalance_excess_gas_and_first_lab_for_heavy_but_not_air():
    c, p, port, _ = scene("WEAPONS HOLD ARMY")
    assert confirm(c, ask(c))["ok"]
    _, orders = observe(p, port, 130, extra=[building("bay", "terran/engineering_bay")])
    assert any(i.reason == "campaign_gas" for i in orders)
    gas = building("gas", "terran/refinery")
    miner = replace(
        unit("miner", "terran/scv", orders=({"ability": "HARVEST_GATHER", "target_tag": "gas"},)), pos=Point2(12, 14)
    )
    _, orders = observe(p, port, 183, gas=210, more=[miner], extra=[gas, building("bay", "terran/engineering_bay")])
    assert any(i.reason == "campaign_release" and i.unit_refs == ("miner",) and i.target == "patch" for i in orders)
    _, orders = observe(
        p, port, 200, gas=180, more=threats("roach", 2), extra=[gas, building("bay", "terran/engineering_bay")]
    )
    assert any(i.type_ref == "terran/barracks_tech_lab" for i in orders)
    _, orders = observe(
        p, port, 250, gas=190, more=threats("mutalisk", 1), extra=[gas, building("bay", "terran/engineering_bay")]
    )
    assert not any(i.type_ref in {"terran/barracks_tech_lab", "terran/marauder"} for i in orders)


def test_dual_clock_and_single_flight(monkeypatch):
    c, p, port, m = scene("PIERCE HOLD FOG")
    call = m.complete

    def during(prompt):
        assert not ask(c)["ok"]
        return call(prompt)

    m.complete = during
    times = iter([0, 1, 55])
    monkeypatch.setattr("api.campaign.monotonic", lambda: next(times))
    assert not confirm(c, ask(c))["ok"]
    assert not port.submitted


def test_relief_goes_to_actual_threatened_base_even_after_investment_expires():
    from tests.runtime.test_adaptive_battle import decide, runtime, soldier

    army = [soldier(str(i), x=100, y=100) for i in range(12)]
    enemy = [soldier("attacker" + str(i), x=43, y=13, owner=1, dps=30) for i in range(6)]
    cc = building("base", "terran/command_center")
    s = runtime()
    s.active_step_id = "attack"
    decide(s, 440, army, enemy, [cc])
    assert s.variables["_battle"]["goal_kind"] == "attack"
    decide(s, 442, army, enemy, [cc, natural()])
    assert s.variables["_battle"]["goal_kind"] == "defend"
    assert s.variables["_battle"]["goal"] == list(natural().placement.center)
    close = [soldier("main" + str(i), x=2, y=4, owner=1, dps=30) for i in range(6)]
    decide(s, 443, army, enemy + close, [cc, natural()])
    assert s.variables["_battle"]["goal"] == [0, 0]


def test_supply_anchor_tracks_local_builder_across_swapped_hall_order():
    from runtime.macro import MacroConfig, plan_macro
    from tests.support.repair_fixtures import CATALOG

    a = building("main", "terran/command_center")
    b = natural()
    builder = replace(unit("miner", "terran/scv"), pos=Point2(36, 14))
    for halls in ([a, b], [b, a]):
        world = state(t=360, minerals=400, used=47, cap=50, units=[builder], buildings=halls)
        orders = plan_macro(world, CATALOG, MacroConfig(enabled=True, race="terran", supply_buffer=4))
        depot = next(i for i in orders if i.type_ref == "terran/supply_depot")
        assert depot.target.distance(b.placement.center) < 5 and depot.unit_refs == ("miner",)


def test_count_both_worker_queues_and_avoid_mining_idle_gas():
    c, p, port, _ = scene("WEAPONS EXPAND ECON")
    observe(p, port, 130)
    confirm(c, ask(c))
    bay = building("bay", "terran/engineering_bay")
    _, orders = observe(p, port, 134, minerals=500, extra=[bay])
    assert any(i.reason == "campaign_gas" for i in orders)
    miners = [
        replace(
            unit(
                f"extra{i}",
                "terran/scv",
                orders=({"ability": "HARVEST_GATHER", "target_tag": "gas" if not i else "patch"},),
            ),
            pos=Point2(15, 14),
        )
        for i in range(11)
    ]
    cc = replace(natural(), production={"queue": ("COMMANDCENTERTRAIN_SCV",)})
    enemies = threats("roach", 3)
    _, orders = observe(
        p, port, 230, gas=280, extra=[cc, bay, building("gas", "terran/refinery")], more=miners + enemies
    )
    assert not any(i.type_ref == "terran/scv" or i.reason == "adaptive_gas" for i in orders)
    assert any(i.reason == "campaign_release" for i in orders)
