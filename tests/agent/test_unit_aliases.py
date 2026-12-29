"""所有单位都要能被一句话叫出来（三族全覆盖）。"""

from __future__ import annotations

from agent.skills import all_unit_aliases, unit_alias_keys
from game import GameCatalog


def test_every_catalog_unit_has_a_chinese_name() -> None:
    catalog = GameCatalog.load_all()
    aliases = all_unit_aliases()
    covered = set(aliases.values())
    missing = [e.id for e in catalog.units if e.id not in covered]
    assert missing == [], f"这些单位叫不出名字：{missing}"


def test_advanced_units_are_addressable() -> None:
    aliases = all_unit_aliases()
    for name, expected in [
        ("大和", "terran/battlecruiser"),
        ("女妖", "terran/banshee"),
        ("雷神", "terran/thor"),
        ("解放者", "terran/liberator"),
        ("航母", "protoss/carrier"),
        ("不朽者", "protoss/immortal"),
        ("风暴战舰", "protoss/tempest"),
        ("雷兽", "zerg/ultralisk"),
        ("飞龙", "zerg/mutalisk"),
    ]:
        assert aliases.get(name) == expected, name


def test_longer_names_win() -> None:
    """ "高阶圣堂武士"不能被"圣堂武士"截胡。"""
    keys = unit_alias_keys()
    assert len(keys[0]) >= len(keys[-1])
