"""Play to WIN: watch, command, repeat until the match ends.

Same decisions as play_session.py, but with an end condition: keep pushing until
run_game's result lands in the port (Victory / Defeat / Tie), because the only verdict
that matters is whether the tool can be commanded to a win.
"""

from __future__ import annotations

import sys
import time

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
MAX_MINUTES = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0

WORKERS = {"terran/scv", "protoss/probe", "zerg/drone"}

# 兵力达到这个数就推进，不再理会家门口那只侦察兵（第 12 局 74 个兵一次没推进过）。
PUSH_ARMY = 30
# 到这个游戏时间还一次没推进过，说明老毛病复发，提前结束这局，别再烧 15 分钟。
ABORT_AFTER = 600.0


def say(t: float, who: str, text: str) -> None:
    print(f"[{t:6.1f}s] {who:<5} {text}", flush=True)


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=25.0) as c:
        deadline = time.monotonic() + MAX_MINUTES * 60
        last_sent: dict[str, float] = {}
        pushed_at: float | None = None
        push_count = 0
        last_result_poll = 0.0
        last_report = 0.0
        enemy_base: tuple[float, float] | None = None

        while time.monotonic() < deadline:
            if enemy_base is None:
                try:
                    ctx = c.get("/api/plan/context").json()
                    geo = ctx.get("map_geometry") or {}
                    starts = geo.get("start_locations") or []
                    if starts:
                        enemy_base = (float(starts[0]["x"]), float(starts[0]["y"]))
                        say(0, "地图", f"敌方出生点 ({enemy_base[0]:.0f},{enemy_base[1]:.0f})")
                except Exception:
                    pass
            try:
                s = c.get("/api/state").json()
                if s.get("session_id"):
                    c.headers.setdefault("X-SC2-Session", s["session_id"])
            except Exception as exc:
                say(0, "!!", f"cockpit unreachable: {exc}")
                time.sleep(5)
                continue

            t = float(s.get("game_time", 0))
            result = s.get("result")
            if not result:
                # /api/state keeps its last live frame after the match ends; /api/health
                # carries the verdict the moment it lands, so a defeat never waits out a
                # timeout again.
                try:
                    result = c.get("/api/health").json().get("result")
                except Exception:
                    result = None
            if result:
                say(t, "结束", f"RESULT: {result}")
                return 0 if "victory" in str(result).lower() else 1
            if not s.get("running"):
                if t - last_result_poll > 20:
                    say(t, "?", "对局未在运行，等待……")
                    last_result_poll = t
                time.sleep(4)
                continue

            p = (s.get("players") or {}).get("0") or {}
            own = [u for u in s.get("units", []) if u.get("owner") == 0]
            workers = [u for u in own if u.get("type_ref") in WORKERS]
            army = [u for u in own if u.get("type_ref") not in WORKERS]
            enemies = [u for u in s.get("units", []) if u.get("owner") == 1]
            bases = [b for b in s.get("buildings", []) if b.get("owner") == 0]
            minerals = int(p.get("minerals", 0))
            used, cap = int(p.get("supply_used", 0)), int(p.get("supply_cap", 0))

            if t - last_report >= 45:
                last_report = t
                kinds = sorted({b.get("type_ref", "").split("/")[-1] for b in bases})
                say(
                    t,
                    "看",
                    f"矿{minerals} 气{int(p.get('vespene', 0))} 人口{used}/{cap} 农民{len(workers)} 兵{len(army)} 建筑{','.join(kinds)}"
                    + (f" 敌{len(enemies)}" if enemies else ""),
                )

            # 早停：到点还一次没推进过，说明部队又在自家基地打转，这局结局已经写好了。
            # 判据是「行为有没有发生」，不是输赢——输赢要跑满 20 分钟才知道，行为一眼可见。
            if t > ABORT_AFTER and push_count == 0:
                say(t, "早停", f"{int(t)}s 一次未推进（兵{len(army)}），老毛病复发，提前结束")
                return 3

            def order(msg: str, every: float = 15.0, *, now: float = t) -> bool:
                """Send a command at most once per `every` game-seconds."""
                nonlocal pushed_at
                last = last_sent.get(msg, -1e9)
                if now - last < every:
                    return False
                last_sent[msg] = now
                say(now, "下令", msg)
                try:
                    r = c.post("/api/command", json={"message": msg}).json()
                except Exception as exc:
                    say(now, "回复", f"(请求失败 {exc})")
                    return False
                runtime = r.get("runtime") or {}
                reply = r.get("reply") or runtime.get("message") or r.get("action") or "?"
                say(now, "回复", f"{reply}" + ("" if r.get("ok") is not False else "  [失败]"))
                if msg == "前压":
                    pushed_at = now
                return True

            barracks = sum(1 for b in bases if b.get("type_ref") == "terran/barracks")
            starports = sum(1 for b in bases if b.get("type_ref") == "terran/starport")
            factories = sum(1 for b in bases if b.get("type_ref") == "terran/factory")
            townhalls = sum(1 for b in bases if "command_center" in b.get("type_ref", ""))
            # 兵营优先铺开：单兵营的产能（18秒/兵）喂不饱战争。
            if barracks < 3 and minerals >= 150 and t > 25:
                order("造兵营", every=30.0)
            if factories < 1 and minerals >= 150 and t > 90:
                order("造空军", every=45.0)
            if starports < 1 and minerals >= 150 and t > 140:
                order("造星港", every=45.0)
            # 开矿别死守 400 矿的门槛:主矿见底时往往凑不齐 400,只会等死。
            # 二基地是第一优先:第11局主矿见底时还在排队开矿,等死。
            if townhalls < 2 and (minerals >= 400 or (t > 240 and minerals < 250)):
                order("开矿", every=30.0)
            # 农民和兵都要按节奏持续补，不再是一次性。
            if len(workers) < 30 and cap - used >= 2 and minerals >= 50:
                order("造农民", every=20.0)
            if minerals >= 100:
                order("造兵", every=10.0)
            if int(p.get("vespene", 0)) >= 100 and starports >= 1:
                order("训练医疗艇", every=30.0)
            if factories >= 1 and int(p.get("vespene", 0)) >= 125:
                order("训练地狱火", every=30.0)

            # 直接下达攻击指令，而不是依赖 flow 策略的自动响应：
            # 之前的对局证明 '守家' 只会切换策略，不会把兵调去拦截。
            # 出击条件:要么敌人压到家门口(防守反击),要么兵力明显占优。
            # 否则把兵攒着,别一波波送。
            near_enemies = [
                e
                for e in enemies
                if e.get("pos")
                and any(
                    abs(float(e["pos"]["x"]) - float(u.get("pos", {}).get("x", 0))) < 25
                    and abs(float(e["pos"]["y"]) - float(u.get("pos", {}).get("y", 0))) < 25
                    for u in army
                )
            ]
            # 目标优先级——第 5~12 局全败在这里：家门口常年趴着一只敌方侦察兵，
            # near_enemies 永远非空 → 永远走防守分支 → 目标永远是那只侦察兵，
            # 整支部队于是在自家基地打转（12 局累计「推进」0 次、「防守」N 次）。
            # 现在推进优先于防守：兵力够就直扑敌方出生点；SC2 的 start_locations
            # 只含敌方出生点（driver/real_game_port.py:297），enemy_base 可以直接用。
            target: dict[str, float] | None = None
            mode = ""
            if len(army) >= PUSH_ARMY and enemy_base is not None:
                target = {"x": enemy_base[0], "y": enemy_base[1]}
                mode = "推进"
            elif near_enemies:
                pos = near_enemies[0]["pos"]
                target = {"x": float(pos["x"]), "y": float(pos["y"])}
                mode = "防守"
            if target is not None and army and (pushed_at is None or t - pushed_at > 20):
                refs = [u.get("unit_ref") for u in army]
                c.post(
                    "/api/command/direct",
                    json={
                        "unit_refs": refs,
                        "action": "attack",
                        "target": {"x": target["x"], "y": target["y"]},
                    },
                ).json()
                say(t, "出击", f"attack {len(refs)} -> ({target['x']:.0f},{target['y']:.0f}) 应战={mode}")
                if mode == "推进":
                    push_count += 1
                pushed_at = t

            time.sleep(5)

        say(0, "超时", "reached the wall-clock limit without a verdict")
    return 2


if __name__ == "__main__":
    sys.exit(main())
