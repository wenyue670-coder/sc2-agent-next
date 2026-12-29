"""Play the agent the way a person would: watch, decide, type a command, watch again.

Run it against a live game and read the transcript:

    python main.py play --game-seconds 600 --map AcropolisLE --macro --no-browser
    python tools/play_session.py http://127.0.0.1:8000 6

What this catches that nothing else does: not whether an endpoint answers, but whether
using the thing is any good. Its first run showed seven 造兵 in four minutes answered by
seven identical "which unit?" questions while 5290 minerals piled up unspent.

Not a test harness. Everything goes through /api/command - the same path the cockpit chat
box uses - and the decisions come from what the state actually shows, so the transcript is
a record of what using this thing feels like.
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
MINUTES = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0

WORKERS = {"terran/scv", "protoss/probe", "zerg/drone"}


def say(t: float, who: str, text: str) -> None:
    print(f"[{t:6.1f}s] {who:<6} {text}", flush=True)


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=20.0) as c:
        said: set[str] = set()
        pushed = False
        deadline = time.monotonic() + MINUTES * 60
        last_report = 0.0

        while time.monotonic() < deadline:
            try:
                s = c.get("/api/state").json()
                if s.get("session_id"):
                    c.headers.setdefault("X-SC2-Session", s["session_id"])
            except Exception as exc:
                say(0, "!!", f"cockpit unreachable: {exc}")
                time.sleep(5)
                continue
            if not s.get("running"):
                time.sleep(3)
                continue

            t = float(s.get("game_time", 0))
            p = (s.get("players") or {}).get("0") or {}
            own = [u for u in s.get("units", []) if u.get("owner") == 0]
            workers = [u for u in own if u.get("type_ref") in WORKERS]
            army = [u for u in own if u.get("type_ref") not in WORKERS]
            enemies = [u for u in s.get("units", []) if u.get("owner") == 1]
            bases = [b for b in s.get("buildings", []) if b.get("owner") == 0]
            minerals = int(p.get("minerals", 0))
            used, cap = int(p.get("supply_used", 0)), int(p.get("supply_cap", 0))

            if t - last_report >= 30:
                last_report = t
                kinds = sorted({b.get("type_ref", "").split("/")[-1] for b in bases})
                say(
                    t,
                    "看",
                    f"矿{minerals} 人口{used}/{cap} 农民{len(workers)} 兵{len(army)} 建筑{','.join(kinds)}"
                    + (f" 敌人可见{len(enemies)}" if enemies else ""),
                )

            def order(msg: str, once_key: str | None = None, *, now: float = t) -> None:
                if once_key is not None:
                    if once_key in said:
                        return
                    said.add(once_key)
                say(now, "我说", msg)
                try:
                    r = c.post("/api/command", json={"message": msg}).json()
                except Exception as exc:
                    say(now, "回复", f"(请求失败 {exc})")
                    return
                reply = r.get("reply") or r.get("error") or r.get("action") or "?"
                ok = r.get("ok")
                say(now, "回复", f"{reply}" + ("" if ok is not False else "   [失败]"))

            # A player watches the supply bar and the mineral counter.
            if cap - used <= 2 and minerals >= 100:
                order("补人口", f"supply{used}/{cap}")
            elif minerals > 700 and len(army) < 10:
                order("造兵", f"bank{minerals // 700}")
            elif t > 90 and len(bases) < 2:
                order("开矿", "expand")
            elif t > 60 and not any("barracks" in b.get("type_ref", "") for b in bases):
                order("建造兵营", "rax")

            if len(army) >= 8 and not pushed:
                pushed = True
                order("前压")
            if enemies and len(army) < 3:
                order("守家", "defend")

            time.sleep(6)

        say(0, "结束", "play session over")
    return 0


if __name__ == "__main__":
    sys.exit(main())
