"""要一个高级兵种，看它会不会自己把前置补齐。

玩家只说一句"造大和"。这个脚本不再帮它建任何东西，只负责：说一次、然后盯着
建筑列表，看依赖链有没有一环一环自己长出来，最后那个单位有没有真的出现。

Usage: python tools/tech_chain_check.py <中文单位名> [base_url] [max_minutes]
"""

from __future__ import annotations

import sys
import time

import httpx

from agent.skills import all_unit_aliases

UNIT = "女妖"
BASE = "http://127.0.0.1:8001"
MAX_MINUTES = 18.0


def main() -> int:
    target_ref = all_unit_aliases().get(UNIT.lower(), UNIT)
    with httpx.Client(base_url=BASE, timeout=25.0) as client:
        deadline = time.monotonic() + MAX_MINUTES * 60
        while time.monotonic() < deadline:
            try:
                if (client.get("/api/state").json() or {}).get("running"):
                    break
            except Exception:
                pass
            time.sleep(4)
        time.sleep(40)

        seen_buildings: set[str] = set()
        seen_units: set[str] = set()
        said = 0.0
        target_seen = False
        while time.monotonic() < deadline:
            try:
                state = client.get("/api/state").json()
                if state.get("session_id"):
                    client.headers.setdefault("X-SC2-Session", state["session_id"])
            except Exception:
                time.sleep(4)
                continue
            if state.get("result"):
                print(f"对局结束：{state.get('result')}", flush=True)
                break
            t = float(state.get("game_time") or 0)
            # 每 60 秒重复一次同一句话：链条要靠重新解析往前走。
            if t - said > 60:
                said = t
                resp = client.post("/api/command", json={"message": f"造{UNIT}"}).json()
                runtime = resp.get("runtime") or {}
                reply = resp.get("reply") or runtime.get("message") or resp.get("action")
                print(f"[{t:6.1f}s] 我说：造{UNIT}", flush=True)
                print(f"           它答：{reply}", flush=True)

            buildings = {b.get("type_ref") for b in (state.get("buildings") or []) if b.get("owner") == 0}
            for ref in sorted(buildings - seen_buildings):
                print(f"[{t:6.1f}s]   ✅ 建筑出现：{ref}", flush=True)
            seen_buildings |= buildings

            units = {u.get("type_ref") for u in (state.get("units") or []) if u.get("owner") == 0}
            for ref in sorted(units - seen_units):
                print(f"[{t:6.1f}s]   ✅ 单位出现：{ref}", flush=True)
            seen_units |= units
            target_seen = target_ref in units
            if target_seen:
                break

            time.sleep(6)

        print("最终建筑：" + ", ".join(sorted(seen_buildings)), flush=True)
        print("最终单位：" + ", ".join(sorted(seen_units)), flush=True)
    return 0 if target_seen else 1


if __name__ == "__main__":
    UNIT = sys.argv[1] if len(sys.argv) > 1 else UNIT
    BASE = sys.argv[2] if len(sys.argv) > 2 else BASE
    MAX_MINUTES = float(sys.argv[3]) if len(sys.argv) > 3 else MAX_MINUTES
    sys.exit(main())
