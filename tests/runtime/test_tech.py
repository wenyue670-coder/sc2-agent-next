"""前置条件解析的三族覆盖测试。"""

from __future__ import annotations

from game import GameCatalog
from runtime.tech import addon_ref_for, explain_chain, missing_prerequisites, morph_source

CATALOG = GameCatalog.load_all()


def test_battlecruiser_needs_the_whole_air_chain() -> None:
    """玩家一句"造大和"，缺的是一整条链，不是一座星港。"""
    missing = missing_prerequisites(CATALOG, {"terran/command_center", "terran/barracks"}, "terran/battlecruiser")
    assert missing == [
        "terran/factory",
        "terran/starport",
        "terran/fusion_core",
        "terran/starport_tech_lab",
    ]
    assert "聚变核心" in explain_chain(CATALOG, missing)


def test_banshee_only_needs_starport_and_techlab() -> None:
    missing = missing_prerequisites(CATALOG, {"terran/barracks", "terran/factory"}, "terran/banshee")
    assert missing == ["terran/starport", "terran/starport_tech_lab"]


def test_nothing_missing_means_train_directly() -> None:
    assert missing_prerequisites(CATALOG, {"terran/barracks"}, "terran/marine") == []


def test_protoss_carrier_chain() -> None:
    missing = missing_prerequisites(CATALOG, {"protoss/nexus", "protoss/pylon"}, "protoss/carrier")
    assert missing == [
        "protoss/gateway",
        "protoss/cybernetics_core",
        "protoss/stargate",
        "protoss/fleet_beacon",
    ]


def test_zerg_mutalisk_needs_lair_then_spire() -> None:
    missing = missing_prerequisites(CATALOG, {"zerg/hatchery", "zerg/spawning_pool"}, "zerg/mutalisk")
    assert "zerg/spire" in missing
    assert missing.index("zerg/lair") < missing.index("zerg/spire")


def test_zerg_lair_does_not_ask_for_another_hatchery() -> None:
    """巢穴是孵化场变态来的：已经有孵化场就不该再要一座。"""
    assert missing_prerequisites(CATALOG, {"zerg/hatchery", "zerg/spawning_pool"}, "zerg/lair") == []


def test_addon_ref_is_derived_from_the_producer() -> None:
    assert addon_ref_for(CATALOG, "terran/siege_tank") == "terran/factory_tech_lab"
    assert addon_ref_for(CATALOG, "terran/marine") is None


def test_every_army_unit_resolves_without_error() -> None:
    """三族每一个作战单位都要能算出依赖链，不能抛异常。"""
    checked = 0
    for entry in CATALOG.units:
        if entry.kind != "army":
            continue
        checked += 1
        missing_prerequisites(CATALOG, set(), entry.id)
    assert checked >= 40


def test_morph_units_report_their_mother() -> None:
    """毒爆虫要跳虫、执政官要两个圣堂武士——这类单位不能当建筑去盖。"""
    assert morph_source(CATALOG, "zerg/baneling") == ("zerg/zergling", 1)
    assert morph_source(CATALOG, "zerg/lurker") == ("zerg/hydralisk", 1)
    assert morph_source(CATALOG, "zerg/ravager") == ("zerg/roach", 1)
    assert morph_source(CATALOG, "zerg/brood_lord") == ("zerg/corruptor", 1)
    assert morph_source(CATALOG, "protoss/archon") == ("protoss/high_templar", 2)


def test_normal_units_have_no_mother() -> None:
    assert morph_source(CATALOG, "terran/marine") is None
    assert morph_source(CATALOG, "protoss/carrier") is None
    assert morph_source(CATALOG, "zerg/mutalisk") is None


def test_morph_unit_prerequisites_are_buildings_only() -> None:
    """变态单位的建筑前置里不能混进单位，否则会被当成建筑去盖。"""
    kinds = {e.id: e.kind for e in list(CATALOG.units) + list(CATALOG.buildings)}
    for ref in ("zerg/baneling", "zerg/lurker", "zerg/brood_lord", "protoss/archon"):
        for need in missing_prerequisites(CATALOG, set(), ref):
            assert kinds.get(need) in ("structure", "addon"), f"{ref} 的前置 {need} 不是建筑"


def test_no_army_unit_chain_contains_a_unit() -> None:
    """全量兜底：三族任何一个作战单位，建筑前置链里都不该出现单位。"""
    kinds = {e.id: e.kind for e in list(CATALOG.units) + list(CATALOG.buildings)}
    offenders = []
    for entry in CATALOG.units:
        if entry.kind != "army":
            continue
        for need in missing_prerequisites(CATALOG, set(), entry.id):
            if kinds.get(need) not in ("structure", "addon"):
                offenders.append(f"{entry.id} -> {need}")
    assert offenders == [], offenders
