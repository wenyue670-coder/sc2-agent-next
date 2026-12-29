"""只用自然语言指挥，把一局真机对局打赢。

和 play_to_win.py 的区别是硬性的：这里**不碰** /api/command/direct，一条直接的
单位指令都不发。所有命令都是人话，全部经过 /api/command 的路由（规则表 + LLM）。
赢不赢由此说明的是"这个东西能不能被人用嘴指挥"，而不是脚本能不能替它打。

Usage: python tools/play_with_words.py [base_url] [max_minutes]
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
MAX_MINUTES = float(sys.argv[2]) if len(sys.argv) > 2 else 25.0
WORKERS = {"terran/scv", "protoss/probe", "zerg/drone"}


def say(t: float, who: str, text: str) -> None:
    print(f"[{t:6.1f}s] {who:<4} {text}", flush=True)


def main() -> int:
    sent: dict[str, float] = {}
    pushed = 0
    with httpx.Client(base_url=BASE, timeout=25.0) as client:
        deadline = time.monotonic() + MAX_MINUTES * 60
        last_report = 0.0
        while time.monotonic() < deadline:
            try:
                state = client.get("/api/state").json()
                if state.get("session_id"):
                    client.headers.setdefault("X-SC2-Session", state["session_id"])
            except Exception as exc:
                say(0, "!!", f"驾驶舱连不上：{exc}")
                time.sleep(5)
                continue
            result = state.get("result")
            if not result:
                try:
                    result = client.get("/api/health").json().get("result")
                except Exception:
                    result = None
            if result:
                say(float(state.get("game_time") or 0), "结束", f"RESULT: {result}")
                print(f"全程只用自然语言，进攻命令下了 {pushed} 次，一次 /api/command/direct 都没用。", flush=True)
                return 0 if "victory" in str(result).lower() else 1
            if not state.get("running"):
                time.sleep(4)
                continue

            t = float(state.get("game_time") or 0)
            player = (state.get("players") or {}).get("0") or {}
            own = [u for u in (state.get("units") or []) if u.get("owner") == 0]
            army = [u for u in own if u.get("type_ref") not in WORKERS]
            workers = [u for u in own if u.get("type_ref") in WORKERS]
            buildings = [b for b in (state.get("buildings") or []) if b.get("owner") == 0]
            barracks = sum(1 for b in buildings if b.get("type_ref") == "terran/barracks")
            minerals = int(player.get("minerals", 0))

            if t - last_report >= 60:
                last_report = t
                say(
                    t,
                    "看",
                    f"矿{minerals} 人口{player.get('supply_used')}/{player.get('supply_cap')} "
                    f"农民{len(workers)} 兵{len(army)} 兵营{barracks}",
                )

            def order(text: str, every: float = 25.0, *, now: float = t) -> None:
                nonlocal pushed
                if now - sent.get(text, -1e9) < every:
                    return
                sent[text] = now
                say(now, "我说", text)
                try:
                    resp = client.post("/api/command", json={"message": text}).json()
                except Exception as exc:
                    say(now, "它答", f"(请求失败 {exc})")
                    return
                runtime = resp.get("runtime") or {}
                reply = resp.get("reply") or runtime.get("message") or resp.get("action") or "?"
                say(now, "它答", str(reply)[:70])
                if "打" in text or "进攻" in text or "压" in text:
                    pushed += 1

            # 说人话：这些句子都不在关键词表里，只有 LLM 认得。
            if barracks < 3 and t > 40:
                order("再来两个兵营", every=45.0)
            if len(workers) < 26:
                order("多造点农民", every=30.0)
            if minerals > 250:
                order("补几个枪兵", every=15.0)
            if t > 150 and minerals > 500:
                order("钱有点多，再开一个矿", every=90.0)
            if len(army) >= 18:
                # 先把散兵收进兵权组，再让它们出门——两句都是人话。
                order("补一下兵", every=40.0)
                order("带兵去打他家", every=40.0)
            time.sleep(5)

        say(0, "超时", "到时间了还没分出胜负")
    return 2


if __name__ == "__main__":
    sys.exit(main())
