"""Independent end-to-end scenarios using the existing pipeline, recorded game frames and a recording port."""

from __future__ import annotations

import json
import time
from dataclasses import replace
from pathlib import Path

from api.game_agent import GameAgent
from core.directive_store import DirectiveObserver
from core.execution_receipts import ExecutionReceipts
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.support.repair_fixtures import building, raw, unit
from tests.support.snapshots import real_frames

ROOT = Path(__file__).resolve().parent
SENTENCES = json.loads((ROOT / "recorded_openings.json").read_text("utf8"))


class Playback:
    """Return a previously recorded response for its exact input. Unknown prompts get no invented answer."""

    def __init__(self):
        self.calls = []

    async def complete_directive_async(self, prompt, system):
        self.calls.append(json.loads(prompt))
        for row in SENTENCES:
            if row["prompt"] == self.calls[-1]:
                return row["raw"]
        raise RuntimeError("No recorded response to this prompt.")


def attach(p, model=None):
    p.config.directive_shadow = True
    p.config.execution_receipts = True
    p.control.receipts = ExecutionReceipts()
    p.control.directives = DirectiveObserver(p.control.session_id)
    return GameAgent(p, model or Playback())


def settle(a, view):
    end = time.monotonic() + 5
    while view["phase"] != "final":
        if time.monotonic() >= end:
            raise TimeoutError("offline response did not finish")
        time.sleep(0.002)
        view = a.poll(view["source_turn"], view["ticket"])
    return view


def accept(a, view):
    data = settle(a, view)
    assert data["confirmation"], data
    return a.confirm(data["confirmation"], request_id=f"confirm-{data['source_turn']}", selected=data["selected"])


def build_production():
    p, port = pipeline(None, macro=False, adaptive=True)
    a = attach(p)
    original = real_frames()[-1]

    def inject(t, n):
        extra = building("prior-barracks", "terran/barracks", queue=("terran/marine",) if not n else ())
        frame = replace(
            original,
            seq=original.seq + t,
            game_time=original.game_time + t,
            units=original.units + tuple(unit("recruit-" + str(j)) for j in range(n)),
            buildings=original.buildings + (extra,),
        )
        return p.on_raw_state(raw(frame))

    inject(1, 0)
    port.clear()
    return a, p, port, inject


def production_case():
    a, p, port, inject = build_production()
    goal = accept(a, a.propose("这盘我想攀科技树的，先把挣钱那摊子铺开。", turn=1))
    view = a.propose("先造两个枪兵，等我通知再守家", turn=2)
    assert not port.submitted and view["confirmation"], view
    ack = accept(a, view)
    assert ack["ok"] and ack == accept(a, view), ack
    rows = []

    def mark():
        mission = a.status()["mission"]
        first = mission["steps"][0]
        rows.append(
            dict(
                status=mission["status"],
                submitted=first["submitted"],
                prior=first["prior_training"],
                queued=first["queued"],
                observed=first["observed"],
                remaining=2 - first["observed"],
            )
        )

    mark()
    for t, n in [(2, 1), (20, 2), (40, 3), (41, 3)]:
        inject(t, n)
        mark()
    assert [r["observed"] for r in rows] == [0, 0, 1, 2, 2] and len(port.of_kind("train")) == 2, rows
    assert rows[-1]["status"] == "awaiting_signal"
    before = a.status()
    result = a.signal(ack["plan_id"])
    assert result["ok"], result
    inject(42, 3)
    inject(43, 3)
    after = a.status()
    assert before["goals"]["opening"] == after["goals"]["opening"]
    return dict(
        preview=view["summary"],
        goal=goal["assignments"],
        progress=rows,
        final=after["mission"],
        receipts=[r["event"] for r in before["receipts"]],
        orders=len(port.of_kind("train")),
    )


def combat_case(guarded=True):
    p, port = pipeline(adaptive=True)
    p.config.combined_arms = "steady"
    if guarded:
        a = attach(p)
    timeline = []
    for t, n in [
        (1, 0),
        (10, 16),
        (11, 16),
        (12, 16),
        (14, 2),
        (15, 2),
        (21, 2),
        (25, 36),
        (32, 36),
        (36, 36),
        (40, 36),
        (45, 36),
        (50, 36),
        (55, 36),
        (60, 36),
        (65, 36),
        (70, 36),
        (75, 36),
        (80, 36),
    ]:
        strategy, actions = feed(p, port, t, n, start=0 if t < 25 else 100, **({"pos": rally(p)} if t > 1 else {}))
        attack = [r for i in actions if i.kind == "attack" for r in i.unit_refs]
        row = dict(
            t=t,
            mode=strategy.variables.get("_battle", {}).get("decision", {}).get("command", {}).get("mode"),
            sent=attack,
        )
        if guarded:
            if t == 1:
                accept(a, a.propose("得让他到处救火，能咬一口是一口。", turn=1))
            if t == 10 or t == 25:
                refs = ["m0", "m1"] if t == 10 else ["m100", "m101"]
                a.bind("主", refs, basis=a.status()["goals"]["version"])
            if t == 14:
                accept(a, a.propose("主力我来带。", turn=2))
            if t == 65:
                accept(a, a.propose("主力交还给你。", turn=3))
            snapshot = a.status()["goals"]
            row.update(human=snapshot["human"], alarm=snapshot["crisis"], goal=snapshot["long"], duty=snapshot["live"])
        timeline.append(row)
    return dict(rows=timeline, blocks=a.status()["blocked"] if guarded else [])
