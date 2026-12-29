"""A manual unit handoff is separate from an explicit strategy cancellation."""

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from game.events import Intent
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.support.repair_fixtures import raw, unit


def attacking():
    p, port = pipeline(macro=False, adaptive=True)
    feed(p, port, 1, 8)
    feed(p, port, 10, 8, pos=rally(p))
    feed(p, port, 11, 8, pos=rally(p))
    return p, port


def handoff_frame(p, port, t, refs, *, reinforcements=()):
    assert p._last_enriched is not None
    gs = p._last_enriched
    units = tuple(
        replace(u, orders=({"ability": "MOVE", "target_point": {"x": 5, "y": 180}},)) if u.unit_ref in refs else u
        for u in gs.units
    ) + tuple(reinforcements)
    port.clear()
    p.on_raw_state(raw(replace(gs, seq=int(t), tick=int(t), game_time=float(t), units=units)))
    assert p.executor is not None and p.pool is not None
    return p.executor.strategies["main"], list(port.submitted)


def test_handing_off_one_marine_keeps_the_remaining_army_running():
    p, port = attacking()
    s, _ = handoff_frame(p, port, 12, {"m0"})
    assert s.status == "RUNNING"
    assert p.pool is not None and "m0" in p.pool.user_leased
    assert "unit_taken_over" in s.observed_events
    assert "user_cancel" not in s.observed_events
    submitted = []
    for t in range(13, 22):
        s, intents = handoff_frame(p, port, t, {"m0"})
        assert s.status == "RUNNING" and "m0" in p.pool.user_leased
        assert all("m0" not in i.unit_refs for i in intents)
        submitted.extend(intents)
    attacks = [i for i in submitted if i.kind == "attack"]
    assert attacks and set(attacks[-1].unit_refs) == {f"m{i}" for i in range(1, 8)}


def test_handing_off_all_units_waits_for_new_recruits_without_stealing_them_back():
    p, port = attacking()
    refs = {f"m{i}" for i in range(8)}
    s, _ = handoff_frame(p, port, 12, refs)
    assert s.status == "RUNNING" and s.active_step_id == "regroup"
    recruits = [replace(unit(f"m{i}"), pos=rally(p)) for i in range(8, 16)]
    handoff_frame(p, port, 13, refs, reinforcements=recruits)
    attacks: list[Intent] = []
    for t in range(14, 26):
        s, intents = handoff_frame(p, port, t, refs)
        assert s.status == "RUNNING"
        assert s.variables.get("_battle", {}).get("failed_waves", 0) == 0
        assert p.pool is not None and refs <= p.pool.user_leased.keys()
        assert all(not refs.intersection(i.unit_refs) for i in intents)
        attacks.extend(i for i in intents if i.kind == "attack")
    assert attacks and set(attacks[-1].unit_refs) == {f"m{i}" for i in range(8, 16)}


@pytest.mark.parametrize("partial", [False, True])
def test_explicit_cancel_still_stops_the_strategy_and_never_restarts(partial):
    p, port = attacking()
    refs = {"m0"} if partial else set()
    handoff_frame(p, port, 12, refs)
    assert p.executor is not None
    p.executor.signal_event("user_cancel", "main")
    for t in (13, 20, 100):
        s, intents = handoff_frame(p, port, t, refs)
        assert s.status == "DONE" and "user_cancel" in s.observed_events
        assert not any(i.kind in {"attack", "move"} for i in intents)


def test_ui_distinguishes_handoff_from_cancelling_the_entire_strategy():
    node = shutil.which("node")
    assert node is not None
    source = (Path(__file__).parents[2] / "browser/static/format.js").as_uri()
    script = f"""import assert from "node:assert/strict";
import {{formatEventName}} from {json.dumps(source)};
assert.match(formatEventName("unit_taken_over"), /单位.*玩家.*其余继续/);
assert.equal(formatEventName("user_cancel"), "玩家明确取消");"""
    result = subprocess.run(
        [node, "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=30
    )
    assert result.returncode == 0, result.stderr
