"""驾驶舱标记的静态守卫：不需要浏览器，也不需要对局。

点击级走查证明这两件事会悄悄退化：
  - 七个快捷指令按钮曾经只有 emoji，文字全靠 hover tooltip——触屏与读屏软件都拿不到；
  - 十个图层开关里有四个不报数据条数，打开后画面不变，玩家分不清"没数据"和"坏了"。
两者都能在 HTML 里机械检查，所以不该只靠人点一遍才发现。
"""

from __future__ import annotations

import re
from pathlib import Path

INDEX = Path(__file__).resolve().parents[2] / "browser" / "static" / "index.html"
MARKUP = INDEX.read_text(encoding="utf-8")

QUICK_BUTTON = re.compile(r"<button[^>]*class=\"btn quick-action\"[^>]*>.*?</button>", re.S)
LAYER_CHECKBOX = re.compile(r'<input type="checkbox" id="layer-([a-z_]+)"')

# 这两个图层由 flow/projection 数据驱动，条数由 JS 写入；其余图层直接读地图层。
# 名单存在的意义是"新增图层必须显式决定要不要报数"，不是豁免。
LAYERS_WITHOUT_COUNT: frozenset[str] = frozenset({"regions", "minerals", "spawns", "tactical"})


def test_every_quick_button_has_a_readable_name() -> None:
    buttons = QUICK_BUTTON.findall(MARKUP)
    assert len(buttons) >= 5, "快捷指令按钮不该消失"
    bad = [b[:60] for b in buttons if "aria-label=" not in b or "qa-text" not in b]
    assert bad == [], "这些快捷按钮只有图标，没有可读名字或可见文字：\n" + "\n".join(bad)


def test_every_optional_layer_reports_whether_it_has_data() -> None:
    layers = set(LAYER_CHECKBOX.findall(MARKUP))
    assert layers, "图层开关不该消失"
    missing = sorted(layer for layer in layers - LAYERS_WITHOUT_COUNT if f'id="layer-{layer}-count"' not in MARKUP)
    assert missing == [], (
        "这些图层打开后可能什么都不画，却没有地方显示条数：\n"
        + "\n".join(missing)
        + "\n（要么加计数位，要么把它加进 LAYERS_WITHOUT_COUNT 并说明为什么不需要）"
    )


def test_the_exempt_layer_list_stays_honest() -> None:
    """豁免名单里的图层必须真的存在，否则名单就成了摆设。"""
    layers = set(LAYER_CHECKBOX.findall(MARKUP))
    stale = sorted(LAYERS_WITHOUT_COUNT - layers)
    assert stale == [], f"豁免名单里的图层已不存在：{stale}"
