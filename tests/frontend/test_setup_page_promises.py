"""The setup page must describe what startup actually does (ADR-0037).

U3 was a documentation-vs-behaviour split: the page saved three fields and run.py
dropped them. The fix makes them apply, which means the page's own wording is now the
thing that can drift. These are plain text assertions so they run without node.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SETUP_HTML = ROOT / "browser" / "static" / "setup.html"
SETUP_JS = ROOT / "browser" / "static" / "setup.js"


def test_setup_page_no_longer_claims_saved_values_are_ignored() -> None:
    text = SETUP_HTML.read_text(encoding="utf-8")
    assert "不会自动执行" not in text, "策略提示还在说保存后不生效，但 run.py 现在会读它"
    assert "不会自动开启" not in text, "自动运营提示还在说保存后不生效，但 run.py 现在会读它"
    assert "下次启动生效" in text, "生效的字段必须在页面上说清楚何时生效"


def test_setup_page_offers_an_unlimited_game_length() -> None:
    """A player must be able to express "no time limit"; a hardcoded 120 cannot say that."""
    text = SETUP_HTML.read_text(encoding="utf-8")
    assert 'id="game-seconds"' in text
    assert 'value="120"' not in text, "游戏秒数不能预填 120：那会让每局正常游戏被限时"
    assert "留空 = 不限时" in text


def test_setup_script_treats_empty_game_seconds_as_no_limit() -> None:
    text = SETUP_JS.read_text(encoding="utf-8")
    assert 'Number($("game-seconds").value) || 0' in text, "留空必须存成 0（不限时），不能兜底成 120"
    assert "|| 120" not in text, "任何 120 兜底都会把限时强加给没要求限时的玩家"
