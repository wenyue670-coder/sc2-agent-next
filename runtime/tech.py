"""前置条件解析：要生产某个单位，还缺哪些建筑，按建造顺序给出。

玩家说"造大和"时，系统此前只会去找星港——找不到就把训练指令永远排队，
玩家等到天荒地老也没有大和。真实的依赖链是：战列巡航舰 需要 星港 + 星港科技实验室
+ 聚变芯体，而这三者又各自有前置。

这里不猜、不写死：全部从 catalog 推导（requires / produced_by / requires_addon /
morphs_from），所以三个种族共用同一套逻辑；新增单位只要 catalog 有数据就自动可用。
"""

from __future__ import annotations

from game import GameCatalog

_ADDON_SUFFIX = {"techlab": "_tech_lab", "reactor": "_reactor"}
_STRUCTURE_KINDS = {"structure", "addon"}
# 合体单位需要几个母体。执政官要两个圣堂武士；其余变态都是一换一。
_MERGE_COUNT = {"protoss/archon": 2}


def _kind_of(catalog: GameCatalog, type_ref: str) -> str:
    try:
        return catalog.resolve(type_ref).kind
    except KeyError:
        return ""


def addon_ref_for(catalog: GameCatalog, type_ref: str) -> str | None:
    """人族单位要求的附属建筑（科技实验室/反应堆）挂在它的生产建筑上。"""
    try:
        entry = catalog.resolve(type_ref)
    except KeyError:
        return None
    if not entry.requires_addon:
        return None
    suffix = _ADDON_SUFFIX.get(str(entry.requires_addon).lower())
    if suffix is None:
        return None
    producers = [p for p in entry.produced_by if _kind_of(catalog, p) != "worker"]
    if not producers:
        return None
    return producers[0] + suffix


def morph_source(catalog: GameCatalog, type_ref: str) -> tuple[str, int] | None:
    """目标由别的单位变态/合体而来时，返回 (母体 type_ref, 需要几个)。

    毒爆虫要先有跳虫、飞蛇要先有刺蛇、执政官要两个高阶圣堂武士。这类单位不能"造"，
    只能先把母体训练出来再对它下变态指令——把母体当建筑去盖是不会有任何反应的。
    """
    try:
        entry = catalog.resolve(type_ref)
    except KeyError:
        return None
    unit_producers = [p for p in entry.produced_by if _kind_of(catalog, p) == "army"]
    if not unit_producers:
        return None
    return unit_producers[0], _MERGE_COUNT.get(type_ref, 1)


def missing_prerequisites(
    catalog: GameCatalog,
    owned: set[str],
    target_ref: str,
    *,
    max_depth: int = 8,
) -> list[str]:
    """按建造顺序返回还缺的建筑/附属建筑（不含 target 自身）。

    owned 是我方已建成建筑的 type_ref 集合。返回空列表表示条件已经满足，可以直接下单。
    """
    ordered: list[str] = []
    visiting: set[str] = set()

    def visit(ref: str, depth: int) -> None:
        if depth > max_depth or ref in visiting:
            return
        visiting.add(ref)
        try:
            entry = catalog.resolve(ref)
        except KeyError:
            return
        for req in entry.requires:
            if req in owned:
                continue
            visit(req, depth + 1)
            if req not in ordered:
                ordered.append(req)
        # 只有建筑才算"还缺的前置"。母体是单位的（毒爆虫要跳虫、执政官要圣堂武士）
        # 走 morph_source 那条路：拿单位当建筑去盖，只会静默失败。
        producers = [p for p in entry.produced_by if _kind_of(catalog, p) in _STRUCTURE_KINDS]
        # 虫族的 lair/hive 由 hatchery 变态而来：morphs_from 已经表达了这层依赖，
        # 不要再把 hatchery 当成"还缺的生产建筑"。
        if entry.morphs_from and entry.morphs_from in owned:
            producers = []
        if producers and not any(p in owned for p in producers):
            choice = producers[0]
            visit(choice, depth + 1)
            if choice not in ordered:
                ordered.append(choice)
        addon = addon_ref_for(catalog, ref)
        if addon and addon not in owned and addon not in ordered:
            ordered.append(addon)

    visit(target_ref, 0)
    return [ref for ref in ordered if ref not in owned]


def explain_chain(catalog: GameCatalog, refs: list[str]) -> str:
    """把依赖链翻译成玩家看得懂的一句话。"""
    names = []
    for ref in refs:
        try:
            names.append(catalog.resolve(ref).display_name_zh or ref)
        except KeyError:
            names.append(ref)
    return " → ".join(names)
