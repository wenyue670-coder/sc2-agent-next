"""driver ↔ burnysc2 API 契约测试：driver 调用的每个 burnysc2 方法真实存在且签名兼容。

参考自 Sora-807/SC2Agent 的同名测试，但契约表按本仓库 driver/real_game_port.py 的
真实调用点逐个列出。作用：升级 burnysc2 时方法被删/改签名会当场红，而不是真机运行时
才炸成"命令发出去了、什么也没发生"。

不需要启动 SC2——直接 inspect 已安装的 sc2 包。今晚的能力 id 坑（MORPHTO_LAIR 不存在、
毒爆虫用错能力名）在真机上花了好几局；这类测试就是为了让它们在 CI 里当场红。
"""

from __future__ import annotations

import inspect

import pytest

# (driver 调用点) -> (承载类名, 方法名, 必需位置参数个数)
# 必需位置参数不含 self：inspect 未绑定方法时第一个参数是 self，跳过。
CONTRACT: dict[str, tuple[str, str, int]] = {
    "move": ("Unit", "move", 1),
    "attack": ("Unit", "attack", 1),
    "hold_position": ("Unit", "hold_position", 0),
    "stop": ("Unit", "stop", 0),
    "patrol": ("Unit", "patrol", 1),
    "follow": ("Unit", "move", 1),  # 跟随的近似实现：move(target_unit.position)
    "train": ("Unit", "train", 1),
    "build": ("Unit", "build", 1),  # build(unit, position=None)：必需 1（要造的东西）
    "research": ("Unit", "research", 1),
    "build_gas": ("Unit", "build_gas", 1),
    "gather": ("Unit", "gather", 1),
    # 通用能力路径：unit(AbilityId, ...) 走 Unit.__call__
    "ability_call": ("Unit", "__call__", 1),
    # BotAI 辅助：
    "do": ("BotAI", "do", 1),
    "find_placement": ("BotAI", "find_placement", 2),  # (building, near)，max_distance 有默认值
    "get_available_abilities": ("BotAI", "get_available_abilities", 1),
}


def _host(mod, name):
    """sc2.unit.Unit 或 sc2.bot_ai.BotAI。"""
    if mod == "Unit":
        from sc2.unit import Unit

        return Unit
    from sc2.bot_ai import BotAI

    return BotAI


def _required_positional(host: type, method: str) -> list[inspect.Parameter]:
    fn = getattr(host, method)
    sig = inspect.signature(fn)
    return [
        p
        for p in list(sig.parameters.values())[1:]
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        and p.default is inspect.Parameter.empty
    ]


@pytest.mark.parametrize("call_site", sorted(CONTRACT))
def test_contract_method_exists(call_site: str) -> None:
    host_name, method, _required = CONTRACT[call_site]
    host = _host(host_name, method)
    assert callable(getattr(host, method, None)), f"{host_name}.{method} 不存在（driver 在 {call_site} 处调用它）"


@pytest.mark.parametrize("call_site", sorted(CONTRACT))
def test_contract_signature_matches(call_site: str) -> None:
    host_name, method, required = CONTRACT[call_site]
    host = _host(host_name, method)
    got = len(_required_positional(host, method))
    assert got == required, f"{host_name}.{method} 必需位置参数 {got} 个，契约表记的是 {required}（{call_site}）"


def test_driver_calls_only_contracted_methods() -> None:
    """守卫的守卫：driver 里出现新的 unit.xxx() 调用时，这里必须同步。

    不完整：只覆盖 real_game_port.py 的文本扫描。契约表的意义就是"改调用点必须改表"。
    """
    from pathlib import Path

    source = Path(__file__).resolve().parents[2] / "driver" / "real_game_port.py"
    text = source.read_text(encoding="utf-8")
    known = {"move", "attack", "hold_position", "stop", "patrol", "train", "build", "research", "build_gas", "gather"}
    import re

    called = {m.group(1) for m in re.finditer(r"unit\.(\w+)\(", text)}
    unknown = sorted(called - known)
    assert unknown == [], f"driver 调用了契约表之外的单位方法：{unknown}"


def test_ability_ids_used_by_catalog_exist() -> None:
    """catalog 里声明的每个能力都必须真实存在——与 test_catalog_matches_sc2 重叠但保持独立。

    今晚的 MORPHTO_LAIR 就是这条会当场红的例子。
    """
    ability_id = pytest.importorskip("sc2.ids.ability_id")
    from game import GameCatalog

    catalog = GameCatalog.load_all()
    bad = []
    for entry in list(catalog.units) + list(catalog.buildings) + list(catalog.upgrades):
        for field in ("production_ability", "research_ability"):
            name = getattr(entry, field, None)
            if name and name not in ability_id.AbilityId.__members__:
                bad.append(f"{entry.id}.{field} = {name}")
    assert bad == [], "这些能力名在 SC2 里不存在：\n" + "\n".join(bad)
