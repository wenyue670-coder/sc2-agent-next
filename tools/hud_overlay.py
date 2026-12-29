"""Desktop always-on-top transparent HUD overlay.

Prerequisite: run.py (or any API server) is already serving on
http://127.0.0.1:8000.  This script opens a small frameless transparent window
pointing to /hud so you can place it above StarCraft II while playing.

Usage:
    python tools/hud_overlay.py [--port 8000] [--click-through]
"""

from __future__ import annotations

import argparse
import sys
import time

import webview  # type: ignore

WINDOW_TITLE = "SC2 HUD"


class HudApi:
    """JS bridge exposed to the HUD page (pywebview only)."""

    def close_window(self) -> None:
        for window in webview.windows:
            window.destroy()


def enable_click_through() -> None:
    """Best-effort Windows click-through using WS_EX_TRANSPARENT."""
    if sys.platform != "win32":
        return
    import ctypes

    time.sleep(0.5)
    hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_TITLE)
    if not hwnd:
        return
    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--click-through", action="store_true", help="让鼠标点击穿透 HUD 窗口（Windows）")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}/hud"
    webview.create_window(
        WINDOW_TITLE,
        url,
        width=340,
        height=460,
        frameless=True,
        transparent=True,
        on_top=True,
        js_api=HudApi(),
    )
    webview.start(enable_click_through) if args.click_through else webview.start()


if __name__ == "__main__":
    main()
