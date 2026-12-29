"""catalog 的生产者与类型名必须和 SC2 自己的数据对得上。

这类错误的特征是"依赖链全建好了，最后一步静默失败"：母舰被写成产自星门（真实是主堡），
宿主的 sc2_name 写成 SWARMHOST（真实是 SWARMHOSTMP）。玩一局很难发现——前置都建完了，
就是不出兵；而这条断言一秒就能指出来。

虫族单位在本项目里刻意记成产自 hatchery/lair/hive（玩家拥有的是这些建筑），SC2 记的是
LARVA。这是有意的建模差异，不是错误，因此豁免。
"""

from __future__ import annotations

import pytest

from game import GameCatalog

CATALOG = GameCatalog.load_all()


def test_every_unit_type_id_exists_in_sc2() -> None:
    typeid = pytest.importorskip("sc2.ids.unit_typeid")
    missing = [e.id for e in CATALOG.units if e.sc2_name not in typeid.UnitTypeId.__members__]
    assert missing == [], f"这些单位的 sc2_name 在 SC2 里不存在，训练时会直接 KeyError：{missing}"


def test_producers_match_sc2_tech_tree() -> None:
    typeid = pytest.importorskip("sc2.ids.unit_typeid")
    trained_from = pytest.importorskip("sc2.dicts.unit_trained_from")
    by_sc2 = {e.sc2_name: e.id for e in list(CATALOG.units) + list(CATALOG.buildings)}
    mismatched: list[str] = []
    for entry in CATALOG.units:
        if entry.id.startswith("zerg/"):
            continue  # 见模块 docstring：幼虫建模差异
        if entry.sc2_name not in typeid.UnitTypeId.__members__:
            continue
        truth = trained_from.UNIT_TRAINED_FROM.get(typeid.UnitTypeId[entry.sc2_name])
        if not truth:
            continue
        expected = {by_sc2.get(t.name) for t in truth}
        if not expected & set(entry.produced_by):
            mismatched.append(
                f"{entry.id}: 我们写 {sorted(entry.produced_by)}，SC2 说 {sorted(x for x in expected if x)}"
            )
    assert mismatched == [], "produced_by 与 SC2 数据不符：\n" + "\n".join(mismatched)


def test_mothership_comes_from_the_nexus() -> None:
    """母舰是主堡造的，不是星门——这条曾经是错的。"""
    assert CATALOG.resolve("protoss/mothership").produced_by == ("protoss/nexus",)


def test_every_building_type_id_exists_in_sc2() -> None:
    """建筑名写错的后果和单位一样隐蔽：前置解析以为建好了，游戏里根本没有这个东西。

    实测抓到 protoss/templar_archives 写成 TEMPLARARCHIVES（SC2 里是 TEMPLARARCHIVE），
    高阶圣堂武士与执政官的整条链都会因此失真。
    """
    typeid = pytest.importorskip("sc2.ids.unit_typeid")
    missing = [e.id for e in CATALOG.buildings if e.sc2_name not in typeid.UnitTypeId.__members__]
    assert missing == [], f"这些建筑的 sc2_name 在 SC2 里不存在：{missing}"


def test_no_two_entries_share_one_sc2_name() -> None:
    """同一个 sc2_name 被两个条目占用，快照映射就会张冠李戴。"""
    seen: dict[str, list[str]] = {}
    for entry in list(CATALOG.units) + list(CATALOG.buildings):
        seen.setdefault(entry.sc2_name, []).append(entry.id)
    dupes = {k: v for k, v in seen.items() if len(v) > 1}
    assert dupes == {}, dupes


def test_every_declared_ability_exists_in_sc2() -> None:
    """production_ability / research_ability 写错的代价：整条链建好，最后一步静默失败。

    真机上撞过一次：zerg/lair 写的 MORPHTO_LAIR 在 SC2 里不存在，apply_errors 刷了
    200 条 KeyError，而玩家只看到"造飞龙"一直卡在巢穴那一步。全量扫出 13 条同类错误。
    """
    ability_id = pytest.importorskip("sc2.ids.ability_id")
    members = ability_id.AbilityId.__members__
    bad: list[str] = []
    for entry in list(CATALOG.units) + list(CATALOG.buildings) + list(CATALOG.upgrades):
        for field in ("production_ability", "research_ability"):
            name = getattr(entry, field, None)
            if name and name not in members:
                bad.append(f"{entry.id}.{field} = {name}")
    assert bad == [], "这些能力名在 SC2 里不存在，用到时会直接 KeyError：\n" + "\n".join(bad)


def test_no_dangling_references_between_catalog_entries() -> None:
    """produced_by / requires / morphs_from 指向的条目必须真的存在。"""
    known = {e.id for e in list(CATALOG.units) + list(CATALOG.buildings) + list(CATALOG.upgrades)}
    dangling: list[str] = []
    for entry in list(CATALOG.units) + list(CATALOG.buildings):
        refs = [("produced_by", r) for r in entry.produced_by]
        refs += [("requires", r) for r in entry.requires]
        if entry.morphs_from:
            refs.append(("morphs_from", entry.morphs_from))
        dangling += [f"{entry.id}.{field} -> {ref}" for field, ref in refs if ref not in known]
    assert dangling == [], "指向不存在的条目：\n" + "\n".join(dangling)
