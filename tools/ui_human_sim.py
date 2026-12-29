"""Human-like UI/API operation simulator with optional visual verification.

This script mimics a player operating the cockpit/HUD:

- opens the cockpit and HUD pages
- reads live state / flow / history / projection
- sends quick commands and a direct map-click command
- optionally uses Playwright to click through the real UI, take screenshots,
  and verify the rendered page is not blank (simple visual recognition).

Usage:
    python tools/ui_human_sim.py
    python tools/ui_human_sim.py --visual
    python tools/ui_human_sim.py --base-url http://127.0.0.1:8000 --visual
"""

from __future__ import annotations

import argparse
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
ARTIFACTS = ROOT / "artifacts"


def _report(name: str, ok: bool, detail: str = "") -> bool:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {name}" + (f" - {detail}" if detail else ""))
    return ok


def _check_screenshot_non_blank(path: Path) -> bool:
    try:
        from PIL import Image, ImageStat
    except Exception:
        print("  (PIL not installed; skip image variance check)")
        return path.exists() and path.stat().st_size > 0

    img = Image.open(path).convert("L")
    stat = ImageStat.Stat(img)
    return stat.stddev[0] > 1.0


def _run_http_steps(base_url: str) -> bool:
    ok = True
    with httpx.Client(base_url=base_url, timeout=5.0) as client:
        client.headers["X-SC2-Session"] = client.get("/api/state").json().get("session_id") or ""
        try:
            ok &= _report("health", client.get("/api/health").status_code == 200)
            ok &= _report("cockpit page", client.get("/").status_code == 200)
            ok &= _report("hud page", client.get("/hud").status_code == 200)

            for endpoint in (
                "/api/state",
                "/api/flow",
                "/api/history",
                "/api/projection",
                "/api/plan/context",
                "/api/maps",
                "/api/plan/audit",
            ):
                r = client.get(endpoint)
                ok &= _report(f"GET {endpoint}", r.status_code == 200)

            r = client.post("/api/plan/advise", json={"message": "先防守再反打", "focus": "auto"})
            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            ok &= _report("plan advise", r.status_code == 200 and data.get("ok") is True, str(data)[:120])

            for cmd in ("前压", "守家", "撤退", "暂停", "恢复", "补兵"):
                r = client.post("/api/command", json={"message": cmd})
                data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                ok &= _report(f"quick command: {cmd}", r.status_code == 200 and "action" in data, str(data)[:120])

            flow = client.get("/api/flow").json()
            groups = flow.get("groups", []) or []
            unit_refs: list[str] = []
            for g in groups:
                unit_refs = g.get("leased_units", []) or []
                if unit_refs:
                    break
            if unit_refs:
                r = client.post(
                    "/api/command/direct",
                    json={"unit_refs": unit_refs, "action": "move", "target": {"x": 10.0, "y": 10.0}},
                )
                ok &= _report("direct map-click command", r.status_code == 200, r.text[:120])
            else:
                _report("direct map-click command", True, "no flow units available; skipped")
        except Exception as exc:
            ok = False
            _report("http simulation", False, str(exc))
    return ok


def _run_visual_steps(base_url: str) -> bool:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("Playwright is not installed. Run:")
        print("  pip install playwright")
        print("  playwright install chromium")
        return False

    ARTIFACTS.mkdir(exist_ok=True)
    ok = True
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        # A non-blank screenshot only proves something was painted. A page whose JS threw
        # halfway through still paints its static shell, so 005's white-screen class of
        # failure could survive this step. Collect what the console actually said.
        console_errors: list[str] = []
        page_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        try:
            page.goto(base_url + "/", wait_until="networkidle")
            page.wait_for_timeout(1000)
            shot = ARTIFACTS / "ui_cockpit.png"
            page.screenshot(path=str(shot))
            ok &= _report("cockpit visual render", _check_screenshot_non_blank(shot), str(shot))

            for tab in ("地图", "生产", "Flow"):
                page.click(f"text={tab}")
                page.wait_for_timeout(300)
                shot = ARTIFACTS / f"ui_tab_{tab}.png"
                page.screenshot(path=str(shot))
                ok &= _report(f"tab visual: {tab}", _check_screenshot_non_blank(shot), str(shot))

            page.fill("#command-input", "把 min_marines 改成 8")
            page.click("button[type=submit]")
            page.wait_for_timeout(500)
            result_text = page.text_content("#command-result") or ""
            ok &= _report("command input visual result", bool(result_text.strip()), result_text[:120])

            page.goto(base_url + "/hud", wait_until="networkidle")
            page.wait_for_timeout(500)
            shot = ARTIFACTS / "ui_hud.png"
            page.screenshot(path=str(shot))
            ok &= _report("hud visual render", _check_screenshot_non_blank(shot), str(shot))

            ok &= _report("no console errors", not console_errors, "; ".join(console_errors[:3]))
            ok &= _report("no uncaught page errors", not page_errors, "; ".join(page_errors[:3]))
        except Exception as exc:
            ok = False
            _report("visual simulation", False, str(exc))
        finally:
            browser.close()
    return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--visual", action="store_true", help="use Playwright to click the real UI and verify screenshots"
    )
    args = parser.parse_args()

    print(f"Base URL: {args.base_url}")
    http_ok = _run_http_steps(args.base_url)
    visual_ok = True
    if args.visual:
        visual_ok = _run_visual_steps(args.base_url)

    print()
    print("HTTP simulation:", "PASS" if http_ok else "FAIL")
    if args.visual:
        print("Visual simulation:", "PASS" if visual_ok else "FAIL")

    if not (http_ok and (not args.visual or visual_ok)):
        print("\nUI HUMAN SIM FAILED")
        return 1
    print("\nUI HUMAN SIM PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
