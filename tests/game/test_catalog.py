"""M1 game catalog tests (ADR-0002 acceptance 1-6)."""

from __future__ import annotations

import copy
import json
import pathlib

import pytest

from game import GameCatalog, TypeRegistry
from game.catalog import CatalogLoadError, load_catalog_dict

CATALOG_DIR = pathlib.Path(__file__).resolve().parents[2] / "game" / "catalog"


@pytest.fixture(scope="module")
def catalog() -> GameCatalog:
    return GameCatalog.load_all()


def _load_dict(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_all_three_race_files_load_and_expose_their_race(catalog: GameCatalog) -> None:
    assert catalog.races == {"terran", "protoss", "zerg"}
    assert len(catalog.source_paths) == 3
    assert len(catalog.units) > 0
    assert len(catalog.buildings) > 0
    assert len(catalog.upgrades) > 0


def test_every_entry_has_zh_localization(catalog: GameCatalog) -> None:
    for registry in (catalog.units, catalog.buildings, catalog.upgrades):
        for entry in registry:
            assert entry.display_name_zh, entry.id
            assert isinstance(entry.description_zh, str), entry.id
            assert isinstance(entry.aliases_zh, tuple), entry.id


def test_query_by_role_capability_kind_and_tag(catalog: GameCatalog) -> None:
    worker_ids = {e.id for e in catalog.units.where(role="worker")}
    assert worker_ids == {"terran/scv", "protoss/probe", "zerg/drone"}

    gather_gas_workers = {e.id for e in catalog.units.where(capability="gather_gas")}
    assert worker_ids <= gather_gas_workers

    army = {e.id for e in catalog.units.where(kind="army")}
    assert {"terran/marine", "protoss/zealot", "zerg/zergling"} <= army

    light_bio = {e.id for e in catalog.units.where(tag="biological", kind="army")}
    assert "terran/marine" in light_bio

    gas_buildings = {e.id for e in catalog.buildings.where(capability="gather_gas")}
    assert {"terran/refinery", "protoss/assimilator", "zerg/extractor"} <= gas_buildings


def test_terran_data_marks_documented_sc2_enum_pitfalls(catalog: GameCatalog) -> None:
    # Old API reference: UpgradeId is SHIELDWALL, not COMBATSHIELD (M2-4 regression).
    combat_shield = catalog.upgrade("terran/combat_shield")
    assert combat_shield.sc2_name == "SHIELDWALL"
    assert combat_shield.research_ability == "RESEARCH_COMBATSHIELD"
    preigniter = catalog.upgrade("terran/infernal_preigniter")
    assert preigniter.sc2_name == "HIGHCAPACITYBARRELS"
    assert preigniter.research_ability == "RESEARCH_INFERNALPREIGNITER"


def test_adding_a_test_unit_needs_no_downstream_code() -> None:
    data = _load_dict(CATALOG_DIR / "terran.json")
    test_unit = copy.deepcopy(data["units"][0])
    test_unit["id"] = "terran/test_unit"
    test_unit["sc2_name"] = "TESTUNIT"
    test_unit["display_name_zh"] = "测试单位"
    test_unit["description_zh"] = "仅用于测试的临时单位。"
    test_unit["aliases_zh"] = ["测试兵"]
    data["units"].append(test_unit)

    loaded = load_catalog_dict(data)
    entries = [e for e in loaded["units"] if e.id == "terran/test_unit"]
    assert len(entries) == 1
    assert entries[0].costs["minerals"] == 50


def test_changing_cost_is_a_data_only_change() -> None:
    data = _load_dict(CATALOG_DIR / "terran.json")
    for unit in data["units"]:
        if unit["id"] == "terran/marine":
            unit["costs"]["minerals"] = 51
            break
    loaded = load_catalog_dict(data)
    marine = next(e for e in loaded["units"] if e.id == "terran/marine")
    assert marine.costs["minerals"] == 51
    # Registry query still works with the same code path.
    registry = TypeRegistry(loaded["units"])
    assert {e.id for e in registry.where(role="army")} >= {"terran/marine"}


def test_schema_rejects_missing_localization_fields() -> None:
    data = _load_dict(CATALOG_DIR / "terran.json")
    unit = data["units"][0]
    unit["display_name_zh"] = ""
    with pytest.raises(CatalogLoadError, match="schema"):
        load_catalog_dict(data)


def test_id_must_belong_to_its_race() -> None:
    data = _load_dict(CATALOG_DIR / "terran.json")
    unit = data["units"][0]
    unit["id"] = "protoss/marine"
    with pytest.raises(CatalogLoadError, match="id must start with"):
        load_catalog_dict(data)


def test_unknown_id_raises(catalog: GameCatalog) -> None:
    with pytest.raises(KeyError):
        catalog.unit("terran/does_not_exist")
    assert catalog.units.get("terran/does_not_exist") is None


def test_registry_is_read_only(catalog: GameCatalog) -> None:
    entries = catalog.units.where(kind="worker")
    assert entries == catalog.units.where(kind="worker")
    with pytest.raises(AttributeError):
        entries[0].id = "mutated"  # type: ignore[misc]
