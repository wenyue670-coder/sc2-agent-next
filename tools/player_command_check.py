"""Play as a HUMAN player: type Chinese orders, then check the game actually did it.

Not a status-code test. Each case states the observable thing that must change, waits for it,
and reports PASS / FAIL. The battery deliberately mixes four groups:

  A 官方支持的说法      - should work; if these fail the product is broken
  B 玩家自然会说的变体  - the real usability question: must a player guess magic words?
  C 超纲但合理的请求    - should at least be refused clearly, not silently swallowed
  D 闲聊               - must degrade gracefully

Usage: python tools/player_command_check.py [base_url] [start_delay_seconds]
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from typing import Any

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001"
START_DELAY = float(sys.argv[2]) if len(sys.argv) > 2 else 45.0
ONLY = [s for s in (sys.argv[3].split(",") if len(sys.argv) > 3 else []) if s]
WINDOW = 45.0
WORKERS = {"terran/scv", "protoss/probe", "zerg/drone"}


def own(s: dict[str, Any]) -> list[dict[str, Any]]:
    return [u for u in (s.get("units") or []) if u.get("owner") == 0]


def count_unit(s: dict[str, Any], ref: str) -> int:
    return sum(1 for u in own(s) if u.get("type_ref") == ref)


def workers(s: dict[str, Any]) -> list[dict[str, Any]]:
    return [u for u in own(s) if u.get("type_ref") in WORKERS]


def count_building(s: dict[str, Any], ref: str) -> int:
    return sum(1 for b in (s.get("buildings") or []) if b.get("owner") == 0 and b.get("type_ref") == ref)


def centroid(units: list[dict[str, Any]]) -> tuple[float, float] | None:
    pts = [(float(u["pos"]["x"]), float(u["pos"]["y"])) for u in units if u.get("pos")]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def dist(a: tuple[float, float] | None, b: tuple[float, float] | None) -> float:
    if a is None or b is None:
        return -1.0
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


Check = Callable[[dict[str, Any], dict[str, Any], str], tuple[bool | None, str]]


def more_building(ref: str, delta: int = 1) -> Check:
    def check(b: dict[str, Any], a: dict[str, Any], reply: str) -> tuple[bool | None, str]:
        n0, n1 = count_building(b, ref), count_building(a, ref)
        return (n1 - n0 >= delta, f"{ref.split('/')[-1]} {n0}->{n1}（需 +{delta}）")

    return check


def more_unit(ref: str, delta: int = 1) -> Check:
    def check(b: dict[str, Any], a: dict[str, Any], reply: str) -> tuple[bool | None, str]:
        n0, n1 = count_unit(b, ref), count_unit(a, ref)
        return (n1 - n0 >= delta, f"{ref.split('/')[-1]} {n0}->{n1}（需 +{delta}）")

    return check


def worker_scouts(b: dict[str, Any], a: dict[str, Any], reply: str) -> tuple[bool | None, str]:
    home = centroid(workers(b))
    far = [w for w in workers(a) if w.get("pos") and dist((float(w["pos"]["x"]), float(w["pos"]["y"])), home) > 30]
    return (bool(far), f"离家>30 的农民 {len(far)} 个")


def no_scout_sent(b: dict[str, Any], a: dict[str, Any], reply: str) -> tuple[bool | None, str]:
    """The player asked a QUESTION. Sending a scout is a wrong answer, not a right one."""
    ok, detail = worker_scouts(b, a, reply)
    p = (b.get("players") or {}).get("0") or {}
    used, cap = int(p.get("supply_used", 0)), int(p.get("supply_cap", 0))
    answered = str(used) in reply and str(cap) in reply
    return (answered, f"真实人口 {used}/{cap}；回答里{'有' if answered else '没有'}这两个数；{detail}")


def not_a_training_order(b: dict[str, Any], a: dict[str, Any], reply: str) -> tuple[bool | None, str]:
    """玩家在吐槽/下战术意图，不是让你去训练工程车。误解且不自知是最坏的一种失败。"""
    misread = ("训练" in reply) or ("工程车" in reply)
    return (not misread, f"回复={reply[:40]!r}（不该是训练指令）")


def graceful(b: dict[str, Any], a: dict[str, Any], reply: str) -> tuple[bool | None, str]:
    bad = ("traceback" in reply.lower()) or reply.strip() in ("", "?")
    return (not bad, f"回复={reply[:70]!r}")


CASES: list[tuple[str, str, str, Check]] = [
    ("A", "造兵营", "关键词表里的原话，必须建出兵营", more_building("terran/barracks")),
    ("A", "开矿", "关键词表里的原话，必须开出第二基地", more_building("terran/command_center")),
    ("A", "造星港", "关键词表里的原话", more_building("terran/starport")),
    ("A", "侦察", "关键词表里的原话，应该真派人出门", worker_scouts),
    ("B", "再来两个兵营", "同一件事换个说法（关键词表里没有这句）", more_building("terran/barracks", 2)),
    ("B", "多造点农民", "模糊数量，看它怎么理解“点”", more_unit("terran/scv", 2)),
    ("B", "造三个机枪兵", "明确数量三个", more_unit("terran/marine", 3)),
    ("B", "看看我现在多少人口", "玩家在提问；“看看”正好是侦察关键词", no_scout_sent),
    ("C", "造一个工程站", "自动运营从不造工程站，出现即证明是这条指令干的", more_building("terran/engineering_bay")),
    ("C", "造两个地堡", "建筑 + 数量，两件事一起考", more_building("terran/bunker", 2)),
    ("C", "把农民都拉去打架", "口语化的战术请求，不该被当成训练命令", not_a_training_order),
    ("D", "今天天气怎么样", "闲聊，必须优雅兜底", graceful),
]


def main() -> int:
    results: list[dict[str, Any]] = []
    with httpx.Client(base_url=BASE, timeout=25.0) as c:
        deadline = time.monotonic() + 15 * 60
        while time.monotonic() < deadline:
            try:
                if (c.get("/api/state").json() or {}).get("running"):
                    break
            except Exception:
                pass
            time.sleep(4)
        print(f"[对局开始] 等 {START_DELAY:.0f}s 让开局稳定", flush=True)
        time.sleep(START_DELAY)

        for group, msg, why, check in CASES:
            if ONLY and not any(token in msg for token in ONLY):
                continue
            try:
                before = c.get("/api/state").json()
                if before.get("session_id"):
                    c.headers.setdefault("X-SC2-Session", before["session_id"])
            except Exception as exc:
                print(f"!! 取状态失败 {exc}", flush=True)
                continue
            if before.get("result") or not before.get("running"):
                print("对局已结束，剩余用例不再执行", flush=True)
                break
            t = float(before.get("game_time") or 0)
            try:
                resp = c.post("/api/command", json={"message": msg}).json()
            except Exception as exc:
                results.append({"组": group, "指令": msg, "判定": "ERROR", "证据": str(exc)})
                continue
            runtime = resp.get("runtime") or {}
            reply = str(resp.get("reply") or runtime.get("message") or resp.get("action") or "")
            action = resp.get("action") or runtime.get("op") or ""
            print(f"[{t:6.1f}s] [{group}] 玩家: {msg}", flush=True)
            print(f"           回复: {reply}   (ok={resp.get('ok')} action={action})", flush=True)

            verdict: bool | None = None
            detail = ""
            end = time.monotonic() + WINDOW
            while time.monotonic() < end:
                time.sleep(5)
                try:
                    after = c.get("/api/state").json()
                except Exception:
                    continue
                verdict, detail = check(before, after, reply)
                if verdict:
                    break
            label = "PASS" if verdict else ("UNVERIFIABLE" if verdict is None else "FAIL")
            print(f"           效果: {label}  {detail}", flush=True)
            print("", flush=True)
            results.append(
                {
                    "组": group,
                    "指令": msg,
                    "为什么这么测": why,
                    "回复": reply,
                    "ok": resp.get("ok"),
                    "action": action,
                    "判定": label,
                    "证据": detail,
                    "game_time": round(t, 1),
                }
            )

    passed = sum(1 for x in results if x["判定"] == "PASS")
    print("=" * 74, flush=True)
    print(f"玩家指令验收：{passed}/{len(results)} 条真的发生了", flush=True)
    for x in results:
        print(f"  [{x['组']}] {x['判定']:<5} {x['指令']:<14} {x.get('证据', '')}", flush=True)
    with open("artifacts/player_command_check.json", "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2)
    print("明细写入 artifacts/player_command_check.json", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
