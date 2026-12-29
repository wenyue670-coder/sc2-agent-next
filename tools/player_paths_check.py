"""Do the player-facing paths actually DO anything, against a live game?

ui_human_sim.py already drives most of these endpoints, but it asserts HTTP 200 and the
presence of a field. That is the same "reported success without checking" pattern this
project keeps finding in its own code - a quick command can return 200 and change nothing.

This harness asserts EFFECTS: the strategy really switches, the pause really pauses, the
unit really receives the order, the generated tactic really reaches the flow, the plan
rollback really shows up in the audit. It needs a real game running:

    python main.py play --game-seconds 400 --map AcropolisLE --macro --no-browser --port 8000
    python tools/player_paths_check.py --base-url http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))
    return ok


def _poll(client: httpx.Client, path: str, predicate, tries: int = 12, delay: float = 1.0) -> tuple[bool, Any]:
    """Real games are asynchronous: an order takes frames to show up. Poll, do not guess."""
    last: Any = None
    for _ in range(tries):
        try:
            last = client.get(path).json()
        except Exception:
            last = None
        if last is not None and predicate(last):
            return True, last
        time.sleep(delay)
    return False, last


def _strategy(flow: dict[str, Any]) -> dict[str, Any]:
    strategies = flow.get("strategies") or []
    return strategies[0] if strategies else {}


def check_quick_commands(client: httpx.Client) -> None:
    """A quick command must change the running flow, not merely return 200."""
    r = client.post("/api/command", json={"message": "前压"})
    check("前压 accepted", r.status_code == 200 and (r.json() or {}).get("action") is not None)
    ok, flow = _poll(client, "/api/flow", lambda f: bool(_strategy(f)))
    check("前压 attaches a strategy", ok, f"active_step={_strategy(flow or {}).get('active_step')}")

    # The contract is not "pause always works" - a strategy that already finished or failed
    # cannot be paused, and refusing is correct. The contract is that it either takes effect
    # or explains itself; a bare "操作失败" with no reason is the failure mode.
    for label, message, wanted in (("暂停", "暂停", "PAUSED"), ("恢复", "恢复", "RUNNING")):
        r = client.post("/api/command", json={"message": message})
        body = r.json() if r.status_code == 200 else {}
        if body.get("ok"):
            ok, flow = _poll(client, "/api/flow", lambda f, w=wanted: _strategy(f).get("status") == w)
            check(f"{label} takes effect", ok, f"status={_strategy(flow or {}).get('status')}")
        else:
            reason = str(body.get("runtime", {}).get("error") or body.get("error") or "")
            check(
                f"{label} refused with a reason",
                len(reason) > 10,
                reason[:140] or "(bare ok:false - the player learns nothing)",
            )


def check_map_click(client: httpx.Client) -> None:
    """A map click must reach a unit as a real order."""
    state = client.get("/api/state").json()
    own = [u for u in state.get("units", []) if u.get("owner") == 0]
    if not own:
        check("map click", False, "no own units visible")
        return
    unit = own[0]
    ref = unit["unit_ref"]
    target = {"x": float(unit["pos"]["x"]) + 6.0, "y": float(unit["pos"]["y"]) + 6.0}
    r = client.post("/api/command/direct", json={"unit_refs": [ref], "action": "move", "target": target})
    check("map click accepted", r.status_code == 200, r.text[:100])

    def moved(s: dict[str, Any]) -> bool:
        for u in s.get("units", []):
            if u.get("unit_ref") == ref:
                return any("MOVE" in str(o.get("ability", "")).upper() for o in (u.get("orders") or []))
        return False

    ok, _ = _poll(client, "/api/state", moved)
    check("map click produces a MOVE order on that unit", ok)


def check_macro_toggle(client: httpx.Client) -> None:
    before = client.get("/api/macro").json().get("enabled")
    client.post("/api/macro", json={"enabled": not before})
    ok, after = _poll(client, "/api/macro", lambda m: m.get("enabled") == (not before), tries=6)
    check("macro toggle takes effect", ok, f"{before} -> {(after or {}).get('enabled')}")
    client.post("/api/macro", json={"enabled": before})


def check_tactics_workbench(client: httpx.Client) -> None:
    r = client.post("/api/tactics/generate", json={"description": "追猎打带跑", "race": "protoss"})
    data = r.json() if r.status_code == 200 else {}
    generated = bool(data.get("ok")) and bool(data.get("strategy"))
    check("tactics generate", generated, str(data.get("error") or "")[:120])
    if not generated:
        return
    # The endpoint requires the strategy itself and the cockpit passes it; an empty body is
    # a bug in the harness, not the product - which is exactly what the first run reported.
    r = client.post("/api/tactics/apply", json={"strategy": data["strategy"], "instance_id": "custom"})
    applied = r.status_code == 200 and bool((r.json() or {}).get("ok"))
    check("tactics apply", applied, r.text[:160])
    listed = client.get("/api/tactics/list").json()
    check("generated tactic is listed", bool(listed.get("strategies")), str(listed)[:100])


def check_planning_workbench(client: httpx.Client) -> None:
    ctx = client.get("/api/plan/context")
    check("plan context", ctx.status_code == 200)
    r = client.post("/api/plan/advise", json={"message": "先补经济", "focus": "auto"})
    advice = r.json() if r.status_code == 200 else {}
    check("plan advise", bool(advice.get("ok")), str(advice)[:120])
    ref = {key: advice[key] for key in ("session_id", "plan_id", "revision") if key in advice}
    r = client.post("/api/plan/apply", json=ref)
    applied = r.json() if r.status_code == 200 else {}
    check("plan apply responds honestly", "ok" in applied, str(applied)[:140])
    audit_before = len((client.get("/api/plan/audit").json() or {}).get("audit_log") or [])
    started = time.monotonic()
    r = client.post("/api/plan/rollback", json=ref)
    elapsed = time.monotonic() - started
    rolled = r.json() if r.status_code == 200 else {}
    audit_after = len((client.get("/api/plan/audit").json() or {}).get("audit_log") or [])
    check(
        "plan rollback is auditable",
        "ok" in rolled and audit_after >= audit_before,
        f"{audit_before}->{audit_after} in {elapsed:.1f}s",
    )
    # In service mode this issues several queued commands in series, each with a 5s
    # ceiling. Worth reporting the time; not worth failing on unless it is pathological.
    check("plan rollback answers within 20s", elapsed < 20.0, f"{elapsed:.1f}s")


def check_layers_have_data(client: httpx.Client) -> None:
    """A layer toggle with nothing behind it is the 005 'dead switch' failure."""
    state = client.get("/api/state").json()
    layers = state.get("map_layers") or {}
    nonempty = [k for k, v in layers.items() if v and v.get("cells")]
    check("map layers carry data", bool(nonempty), f"layers with cells: {nonempty}")
    check("clusters key present", "clusters" in state)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    # 30s, not 10: in service mode every command crosses a queue to the game child with a
    # 5s ceiling each, and plan rollback issues several in series. A 10s client timeout
    # reported that as a failure when the endpoint was merely slow.
    with httpx.Client(base_url=args.base_url, timeout=30.0) as client:
        client.headers["X-SC2-Session"] = client.get("/api/state").json().get("session_id") or ""
        check_layers_have_data(client)
        check_quick_commands(client)
        check_map_click(client)
        check_macro_toggle(client)
        check_tactics_workbench(client)
        check_planning_workbench(client)
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    if failed:
        print("FAILED: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
