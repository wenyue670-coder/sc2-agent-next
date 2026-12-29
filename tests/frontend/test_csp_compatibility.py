"""CSP 兼容性（12 项里的 #9）。

真实浏览器验证只在 CI 的 ui-sim job 里跑（本机 Edge 在受限令牌下 mojo FATAL），所以把
"CSP 会不会把驾驶舱打死"的必要条件变成静态断言：
- 没有内联 <script>（否则 script-src 'self' 会挡掉它）
- 没有内联事件处理器（onclick=... 同理）
- 没有跨源脚本/样式/请求（img-src / connect-src 都是 'self'）
"""

from __future__ import annotations

import pathlib
import re

STATIC = pathlib.Path(__file__).resolve().parents[2] / "browser" / "static"
HTML_FILES = sorted(STATIC.glob("*.html"))
JS_FILES = sorted(STATIC.glob("*.js"))


def test_there_is_html_to_check() -> None:
    assert HTML_FILES, "没找到 HTML，路径可能写错了"


def test_no_inline_scripts() -> None:
    for path in HTML_FILES:
        text = path.read_text(encoding="utf-8")
        inline = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>", text, flags=re.IGNORECASE)
        assert inline == [], f"{path.name} 有内联脚本，CSP 的 script-src self 会挡住它：{inline}"


def test_no_inline_event_handlers() -> None:
    for path in HTML_FILES:
        text = path.read_text(encoding="utf-8")
        handlers = re.findall(r"\son[a-z]+\s*=", text, flags=re.IGNORECASE)
        assert handlers == [], f"{path.name} 有内联事件处理器：{sorted(set(handlers))}"


def test_no_cross_origin_resources() -> None:
    offenders: list[str] = []
    for path in HTML_FILES:
        text = path.read_text(encoding="utf-8")
        offenders += re.findall(r"<(?:script|link)[^>]*(?:src|href)=.https?://[^>]+", text, flags=re.IGNORECASE)
    for path in JS_FILES:
        text = path.read_text(encoding="utf-8")
        offenders += re.findall(r"fetch\(\s*.https?://", text)
    assert offenders == [], f"这些资源是跨源的，会被 CSP 挡住：{offenders}"
