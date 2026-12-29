"""P0 contract. Only recorded ports and synthetic observations are used."""

from types import SimpleNamespace

from core.execution_receipts import ExecutionReceipts, observe
from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2
from game.events import GameEvent, Intent
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.offline.test_mission import cockpit, frame, preview, request
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import raw, state, unit

GOAL = Point2(45, 40)
ECHO = {"ability": "ATTACK", "target_point": {"x": 45, "y": 40}}


def rows(p, event):
    log = p.control.receipts.snapshot(300)
    assert log["fault"] is None
    return [r for r in log["recent"] if r["event"] == event]


def sample(prior=False, capacity=256):
    w = state(t=1, units=[unit("u", orders=(ECHO,) if prior else ())])
    p = SimpleNamespace(
        control=SimpleNamespace(
            session_id="one",
            revision=0,
            runner=SimpleNamespace(plan_id="plan", task=None),
            receipts=ExecutionReceipts(capacity),
        ),
        pool=SimpleNamespace(user_leased=set()),
        port=RecordingPort(),
        _last_enriched=w,
    )
    return p


def submit(p, key=None):
    move = Intent(kind="attack", unit_refs=("u",), target=GOAL, intent_id=key)
    observe(p, "submitted", "tactical", [move])
    return rows(p, "submitted")[-1]["id"]


def advance(p, t, orders=(), events=()):
    p._last_enriched = state(t=t, units=[unit("u", orders=orders)])
    observe(p, "frame", events)


def test_off_by_default_and_player_orders_own_their_units():
    for enabled in (False, True):
        port = RecordingPort()
        p = LivePipeline(LivePipelineConfig(execution_receipts=enabled), port=port)
        payload = p.on_raw_state(raw(state(t=1, units=[unit("u")])))
        assert ("execution_receipts" in payload) == enabled
        assert p.submit_direct_command(["u"], "move", GOAL)["ok"]
        assert len(port.submitted) == 1 and "u" in p.pool.user_leased
        if enabled:
            assert [r["source"] for r in rows(p, "submitted")] == ["player"]
            assert not p.control.receipts.tracking


def test_mission_recording_keeps_existing_failure_and_does_not_retry():
    c, p, port = cockpit(None)
    p.control.receipts = ExecutionReceipts()
    _, ref = preview(c, "先造两个枪兵，等我通知再守家")
    result = request(c, ref)
    assert result["ok"] and request(c, ref) == result
    ids = rows(p, "submitted")
    assert len(ids) == 1 and ids[0]["plan_id"] == ref["plan_id"] and ids[0]["source"] == "explicit"
    row = rows(p, "mission_progress")[-1]["steps"][0]
    assert row["command_id"] == ids[0]["task_id"] and row["queued"] == 1 and row["observed"] == 0
    port.apply_errors.append(dict(intent_id=port.submitted[0].intent_id, error_seq=1, reason="rejected"))
    assert frame(p, 1)["mission"]["status"] == "failed"
    frame(p, 2)
    assert len(rows(p, "rejected")) == 1 and rows(p, "rejected")[0]["submission"] == ids[0]["id"]
    assert len(port.submitted) == 1


def test_control_phase_and_actual_main_order_are_separate():
    p, port = pipeline(adaptive=True)
    p.config.combined_arms = "steady"
    p.control.receipts = ExecutionReceipts()
    feed(p, port, 1, 0)
    for t, n in [(10, 16), (11, 16), (14, 2)]:
        feed(p, port, t, n, pos=rally(p))
    phases = [(r["seq"], r["phase"], r["mode"]) for r in rows(p, "tactical_state")]
    assert (10, "attack", "regroup") in phases and (11, "attack", "advance") in phases
    assert (14, "retreat", "withdraw") in phases
    assert [r["seq"] for r in rows(p, "submitted") if r["kind"] == "attack"] == [11]
    assert {r["source"] for r in rows(p, "submitted")} == {"tactical", "automatic"}


def test_native_echo_requires_new_matching_order_and_never_infers_hit():
    p = sample()
    j = submit(p)
    advance(p, 1, [ECHO])
    advance(p, 2, [dict(ECHO, target_point={"x": 12, "y": 20})])
    assert not rows(p, "native_echo")
    hit = GameEvent(9, 3, 3.0, "unit_took_damage", {"owner": 1, "unit_ref": "enemy", "amount": 15})
    for t in [3, 4]:
        advance(p, t, [ECHO], [hit])
    assert [r["submission"] for r in rows(p, "native_echo")] == [j]
    assert [r["hit_confirmed"] for r in rows(p, "enemy_damage_seen")] == [False]


def test_existing_echo_timeout_and_takeover():
    p = sample(True)
    submit(p)
    advance(p, 2, [ECHO])
    assert rows(p, "order_already_present") and not rows(p, "native_echo")
    submit(p)
    advance(p, 23, [ECHO])
    assert rows(p, "echo_unknown") and not rows(p, "native_echo")
    submit(p)
    p.pool.user_leased.add("u")
    advance(p, 24, [ECHO])
    assert len(rows(p, "ownership_lost")) == 1 and not rows(p, "native_echo")


def test_ambiguous_ids_gap_and_missing_cursor_are_not_a_rejection():
    p = sample()
    for key in [None, None, "same", "same"]:
        submit(p, key)
    p.port.apply_errors.extend(
        [
            {"reason": "old"},
            {"error_seq": 3, "intent_id": "intent:attack:any"},
            {"error_seq": 4, "intent_id": "same"},
            {"error_seq": 5, "intent_id": None},
        ]
    )
    advance(p, 2)
    advance(p, 3)
    assert not rows(p, "rejected")
    assert len(rows(p, "unmatched_error")) == 3
    assert len(rows(p, "error_history_uncertain")) == len(rows(p, "ambiguous_id")) == 1
    assert rows(p, "error_gap")[0]["last"] == 2


def test_reset_and_bounded_detached_snapshots():
    p = sample(capacity=5)
    for i in range(12):
        submit(p, str(i))
    v = p.control.receipts.snapshot()
    assert v["evicted"] > 0 and len(v["recent"]) == 5
    v["recent"].clear()
    assert p.control.receipts.snapshot()["recent"]
    p.port.apply_errors.append(dict(error_seq=2, intent_id="11"))
    p.control.session_id = "two"
    advance(p, 2, [ECHO])
    assert not rows(p, "native_echo") and not rows(p, "rejected") and not rows(p, "submitted")
    submit(p)
    advance(p, 1, [ECHO])
    assert not rows(p, "native_echo") and p.control.receipts.epoch == 3


def test_failed_observer_does_not_block_actions_or_leak_last_receipt(monkeypatch):
    p = LivePipeline(LivePipelineConfig(execution_receipts=True), port=RecordingPort())

    def broken(*args):
        raise RuntimeError("observer fault")

    monkeypatch.setattr(p.control.receipts, "frame", broken)
    result = p.on_raw_state(raw(state(t=1, units=[unit("u")])))
    assert result["execution_receipts"] == {"disabled": True, "fault": "RuntimeError"}
    assert p.submit_direct_command(["u"], "move", GOAL)["ok"] and len(p.port.submitted) == 1
