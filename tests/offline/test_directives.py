"""Contracts for P1's intent/authority history. All ports are local recording doubles."""

from dataclasses import replace

import pytest

from core.directive_store import DirectiveObserver, DirectiveStore
from core.live_pipeline import LivePipeline, LivePipelineConfig
from game import Point2
from tests.core.test_sustain_cycle import feed, pipeline, rally
from tests.support.fake_port import RecordingPort
from tests.support.repair_fixtures import raw, state, unit

BASE = {"主": "压", "后": "工", "经济": "采", "侦察": "探"}
GOAL = {"cmd": "open", "plan": BASE, "text": "优先发展，侦察不断，稳住了再压。", "name": "稳住"}


def event(s, cmd, **args):
    return dict(
        session_id=s.session_id,
        event_id=f"e{s.version}",
        basis=s.version,
        confirmed=True,
        source="observation" if cmd in {"start", "clear"} else "player",
        payload=dict(cmd=cmd, **args),
    )


def send(s, cmd, **args):
    d = event(s, cmd, **args)
    result = s.apply(d)
    assert result["ok"], result
    return d["event_id"]


def opened():
    s = DirectiveStore("one")
    send(s, **GOAL)
    return s


def test_preframe_open_is_immutable_and_saved_is_not_approved():
    s = opened()
    old = s.snapshot()
    send(s, "save", name="备", plan={"主": "工"})
    assert s.view()["long"] == BASE
    send(s, "run", name="备")
    send(s, "save", name="备", plan={"主": "探"})
    assert s.goal.plan == {"主": "工"}
    old["opening"]["plan"].clear()
    old["tasks"].clear()
    old["debrief"]["events"][0]["details"]["plan"].clear()
    assert s.opening.plan == BASE and s.view()["live"] == {"主": "工"}
    assert s.audit[0]["details"]["plan"] == BASE
    assert s.apply(event(s, **GOAL))["error"] == "already_opened"
    assert s.apply(event(s, "drop", name="备"))["error"] == "active_plan"
    send(s, "undo")
    assert s.view()["long"] == BASE and s.goal_version == 3


def test_approved_edit_during_alarm_wins_over_old_snapshot():
    s = opened()
    econ = s.active["经济"]["task_id"]
    send(s, "start", scope=["主", "后"])
    send(s, "temp", team="后", action="矿")
    send(s, "edit", team="主", action="工")
    assert s.view()["live"] == {**BASE, "主": "家", "后": "矿"}
    send(s, "rebase", site="二矿")
    send(s, "clear")
    assert s.view()["live"] == {**BASE, "主": "工"}
    assert s.active["经济"]["task_id"] == econ
    assert s.goal_id == "e0" and s.site == "二矿"
    assert s.opening.plan == BASE and s.goal.plan["主"] == "工"
    send(s, "undo")
    assert s.view()["long"] == BASE
    assert s.active["主"]["blocked_by"] == "no_current_advance"


def test_two_warnings_can_clear_out_of_order_and_keep_manual_ownership():
    s = opened()
    send(s, "start", scope=["主", "后"], episode="A")
    send(s, "start", scope=["主"], episode="B")
    send(s, "temp", team="主", action="矿", episode="B")
    assert s.apply(event(s, "temp", team="经济", action="探", episode="B"))["error"] == "outside_scope"
    send(s, "take", team="主")
    send(s, "clear", episode="A")
    assert "主" not in s.view()["live"] and s.view()["live"]["后"] == "工"
    send(s, "give", team="主")
    assert s.view()["live"]["主"] == "矿"
    send(s, "clear", episode="B")
    assert s.view()["live"] == BASE and not s.view()["crisis"]
    assert not s.apply(event(s, "clear", episode="B"))["ok"]


def test_temporary_order_ticket_and_expiry_do_not_rewrite_the_goal():
    s = opened()
    ticket = send(s, "insert", team="主", action="矿", until=15.0)
    next_id = send(s, "insert", team="主", action="探", until=17)
    assert s.apply(event(s, "finish", team="主", ticket=ticket))["error"] == "wrong_ticket"
    assert s.view()["live"]["主"] == "探"
    send(s, "finish", team="主", ticket=next_id)
    assert s.view()["live"] == BASE
    send(s, "insert", team="主", action="工", until=5)
    s.frame(4, seq=1)
    assert s.view()["live"]["主"] == "工"
    s.frame(5, seq=2)
    assert s.goal_version == 1 and s.view()["live"] == BASE
    assert s.apply(event(s, "insert", team="主", action="矿", until=5))["error"] == "expired"
    send(s, "insert", team="主", action="矿", until=30)
    send(s, "edit", team="主", action="停")
    assert not s.insertions
    s.frame(31, seq=3)
    assert s.view()["live"]["主"] == "停"


def test_cancel_is_a_barrier_but_pause_is_reversible():
    s = opened()
    send(s, "edit", team="后", action="探")
    send(s, "start")
    send(s, "pause", team="主")
    send(s, "cancel", team="后")
    send(s, "clear")
    assert not s.apply(event(s, "undo"))["ok"]
    assert s.view()["live"] == {"经济": "采", "侦察": "探"}
    send(s, "resume", team="主")
    assert "主" in s.view()["live"] and "后" not in s.view()["long"]
    send(s, "cancel")
    s.frame(100, seq=2, danger=True)
    assert not s.active and not s.view()["long"] and s.opening.plan == BASE
    assert not s.apply(event(s, "undo"))["ok"]


def test_stop_attack_survives_crisis_handover_and_undo():
    s = opened()
    s.frame(1, seq=1, danger=False, advance=True)
    assert s.active["主"]["eligible"]
    s.stop_attack()
    send(s, "start")
    send(s, "take", team="主")
    send(s, "edit", team="主", action="工")
    send(s, "undo")
    send(s, "give", team="主")
    send(s, "clear")
    s.frame(2, seq=2, danger=False, advance=True)
    assert s.active["主"]["blocked_by"] == "stopped"
    send(s, "resume_attack")
    assert not s.active["主"]["eligible"]
    s.frame(3, seq=3, danger=False, advance=True)
    assert s.active["主"]["eligible"]


def test_ownership_expiry_and_alarm_are_projected_atomically():
    s = opened()
    send(s, "bind", team="主", refs=["x"])
    send(s, "insert", team="主", action="工", until=10)
    s.frame(1, seq=1, leased={"x"}, alive={"x"}, danger=False, advance=True)
    assert s.active["主"]["blocked_by"] == "leased"
    n = s.serial
    s.frame(10, seq=2, danger=True, leased=set(), alive={"x"})
    assert s.active["主"]["action"] == "家" and not s.insertions
    assert not any(r["action"] == "压" and r["eligible"] and r["window_id"] > n for r in s.windows)
    assert s.audit[-1]["details"]["expired"][0]["team"] == "主"
    assert s.audit[-1]["details"]["ownership"] == ["x"]


def test_unknown_stale_duplicate_and_one_safe_frame_never_clear():
    s = opened()
    s.frame(10, seq=1, danger=True)
    s.frame(11, seq=2, danger=False, advance=True)
    s.frame(11, seq=3, danger=False, advance=True)
    s.frame(12, seq=3, danger=False, advance=True)
    s.frame(9, seq=4, danger=False, advance=True)
    assert s.view()["crisis"]
    s.frame(12, seq=4)
    s.frame(13, seq=5, danger=False, advance=True)
    assert s.view()["crisis"] and not s.pressure
    s.frame(14, seq=6, danger=False, advance=True)
    assert not s.view()["crisis"] and s.active["主"]["eligible"]
    s.frame(15, seq=7)
    assert not s.active["主"]["eligible"]


@pytest.mark.parametrize(
    "case", ["candidate", "missing_confirmation", "stale", "other_session", "authority", "invalid", "collision"]
)
def test_no_untrusted_write(case):
    s = opened()
    value = event(s, "edit", team="主", action="工")
    changes = {
        "candidate": {"source": "candidate"},
        "missing_confirmation": {"confirmed": False},
        "stale": {"basis": 0},
        "other_session": {"session_id": "other"},
        "authority": {"source": "observation"},
        "invalid": {"payload": {"cmd": "run", "name": "x", "until": 123}},
        "collision": {"event_id": "e0"},
    }
    assert not s.apply({**value, **changes[case]})["ok"]
    assert s.version == 1 and s.goal.plan == BASE and len(s.audit) == 1


def test_delayed_reply_rejected_and_same_event_deduplicated_after_undo():
    s = opened()
    req = event(s, "edit", team="主", action="工")
    delayed = {**event(s, "take", team="主"), "event_id": "late"}
    assert s.apply(req)["ok"]
    send(s, "undo")
    assert s.apply(req)["duplicate"]
    assert s.apply(delayed)["error"] == "stale"
    assert s.view()["live"] == BASE
    before = s.version
    for j, op in enumerate(["abort", "query"]):
        assert s.apply({**event(s, op, name="稳住"), "event_id": f"read{j}"})["ok"]
    assert s.version == before


def replay_pipeline():
    p = LivePipeline(LivePipelineConfig(directive_shadow=True, execution_receipts=True), port=RecordingPort())
    s = p.control.directives.store
    assert p.record_directive(event(s, **GOAL))["ok"]
    assert p._last_enriched is None and not p.port.submitted
    return p, s


def test_pipeline_default_off_and_no_new_published_fields():
    p = LivePipeline(LivePipelineConfig(), port=RecordingPort())
    assert p.record_directive({})["error"] == "disabled"
    assert "directive_shadow" not in p.on_raw_state(raw(state(t=1, units=[unit("u")])))


def test_pipeline_observes_one_selected_unit_at_click_time_no_extra_orders():
    p, s = replay_pipeline()
    assert p.record_directive(event(s, "bind", team="主", refs=["u", "v"]))["ok"]
    before = p.on_raw_state(raw(state(t=1, units=[unit("u"), unit("v")])))["directive_shadow"]
    assert before["tasks"]["主"]["available"] == ["u", "v"]
    version = before["version"]
    assert p.submit_direct_command(["u"], "move", Point2(45, 40))["ok"]
    assert len(p.port.submitted) == 1 and "u" in p.pool.user_leased
    after = p.latest_state["directive_shadow"]
    assert after["tasks"]["主"]["available"] == ["v"] and after["version"] > version
    assert before["tasks"]["主"]["available"] == ["u", "v"]
    assert s.apply(event(s, "bind", team="后", refs=["u"]))["error"] == "already_bound"
    assert p.submit_direct_command(["v"], "move", Point2(45, 40))["ok"]
    assert s.active["主"]["blocked_by"] == "leased" and len(p.port.submitted) == 2
    assert "主" not in s.view()["live"] and s.goal.plan == BASE
    assert p.record_directive(event(s, "give", team="主"))["ok"]
    assert s.active["主"]["blocked_by"] == "leased"


def test_dead_unit_never_returns_with_lease_without_rebinding():
    s = opened()
    send(s, "bind", team="主", refs=["u"])
    s.frame(1, seq=1, alive={"u", "v"}, leased={"u"})
    s.frame(2, seq=2, alive={"v"}, leased=set())
    assert s.active["主"]["blocked_by"] == "unavailable"
    send(s, "rebase", site="backup")
    assert not s.active["主"]["available"]
    send(s, "bind", team="主", refs=["v"])
    assert s.active["主"]["available"] == ["v"]


def test_automatic_retreat_and_stop_observed_from_real_pipeline():
    p, port = pipeline(adaptive=True)
    p.config.combined_arms = "steady"
    p.control.directives = DirectiveObserver(p.control.session_id)
    s = p.control.directives.store
    assert p.record_directive(event(s, **GOAL))["ok"]
    feed(p, port, 1, 0)
    for t in [10, 11, 12]:
        feed(p, port, t, 16, pos=rally(p))
    assert s.active["主"]["eligible"] and s.active["主"]["action"] == "压"
    feed(p, port, 14, 2, pos=rally(p))
    assert s.view()["crisis"] and s.active["主"]["action"] == "家"
    assert s.view()["live"]["经济"] == "采" and s.view()["live"]["侦察"] == "探"
    assert p.runtime_handler({"op": "stop_attack"})["ok"]
    assert p.latest_state["directive_shadow"]["stop_attack"] and s.stopped
    assert not p.latest_state["directive_shadow"]["can_dispatch"]


def test_reset_on_new_session_rejects_old_replies_and_ends_close_windows():
    p, s = replay_pipeline()
    gs = state(t=2, units=[unit("u")])
    p.on_raw_state(raw(gs))
    old = event(s, "edit", team="主", action="矿")
    p.port.last_result = "Victory"
    end = p.on_raw_state(raw(replace(gs, seq=3, game_time=3)))["directive_shadow"]
    assert end["ended"] and not end["live"] and end["debrief"]["closed_count"] == 4
    assert p.record_directive(old)["error"] == "ended"
    p.port.last_result = None
    p.control.session_id = "new-game"
    assert p.record_directive(old)["error"] == "session"
    view = p.on_raw_state(raw(state(t=1, units=[unit("u")])))["directive_shadow"]
    assert view["opening"] is None and not view["tasks"] and not view["debrief"]["events"]


def test_rewind_same_session_must_invalidate_pre_rewind_version():
    p, s = replay_pipeline()
    p.on_raw_state(raw(state(t=10, units=[unit("u")])))
    old = event(s, "edit", team="主", action="探")
    p.on_raw_state(raw(state(t=2, units=[unit("v")])))
    assert p.record_directive(old)["error"] == "stale"
    assert not p.latest_state["directive_shadow"]["tasks"]


def test_failure_isolated_from_game_and_no_stale_snapshot(monkeypatch):
    p, s = replay_pipeline()
    p.on_raw_state(raw(state(t=1, units=[unit("u")])))

    def fail(*_a, **_kw):
        raise RuntimeError("broken observer")

    monkeypatch.setattr(s, "frame", fail)
    view = p.on_raw_state(raw(state(t=2, units=[unit("u")])))["directive_shadow"]
    assert view["fault"] == "RuntimeError" and not view["tasks"]
    assert p.record_directive(event(s, "cancel"))["error"] == "shadow_fault"
    assert p.submit_direct_command(["u"], "move", Point2(45, 40))["ok"] and len(p.port.submitted) == 1


def test_bounded_debrief_closed_windows_are_never_relabelled_as_success():
    s = opened()
    for j in range(1, 555):
        s.frame(j, seq=j, danger=False, advance=bool(j % 2), receipt_cursor=j)
    d = s.snapshot(full=True)["debrief"]
    assert len(d["closed"]) == 512 and d["closed_evicted"] > 0 and len(d["events"]) == 512 and d["events_evicted"] > 0
    assert {v["verdict"] for v in d["closed"]} == {"blocked", "unverified"}
    assert all(v["first_proof"] is None for v in d["closed"])
    assert len(s.snapshot()["debrief"]["closed"]) == 4 and d["closed"][-1]["receipt_end"] == 553


def test_p0_requires_exact_order_echo_and_never_relabels_a_closed_window():
    s = opened()
    send(s, "bind", team="主", refs=["u"])
    s.frame(1, seq=1, danger=False, advance=True, alive={"u", "v"})
    order = dict(event="submitted", id=1, seq=1, game_time=1, source="tactical", kind="attack", units=["u", "v"])
    echo = dict(event="native_echo", id=2, seq=1, game_time=1, submission=1, unit="u")
    s.observe_receipts(
        [{**order, "source": "player"}, {**order, "units": ["v"]}, {**order, "kind": "move"}, {**order, "seq": 0}]
    )
    assert not s.active["主"]["first_order"]
    s.observe_receipts([order, {**echo, "submission": 8}, {**echo, "unit": "v"}])
    assert s.active["主"]["first_order"] == dict(receipt=1, seq=1, units=["u"])
    assert s.active["主"]["first_proof"] is None
    send(s, "take", team="主")
    send(s, "give", team="主")
    s.frame(2, seq=2, danger=False, advance=True)
    s.observe_receipts([{**echo, "game_time": 2, "seq": 2}])
    assert s.active["主"]["first_proof"] is None
    assert all(w["first_proof"] is None for w in s.windows)
    s.observe_receipts(
        [{**order, "seq": 2, "game_time": 2, "id": 8}, {**echo, "seq": 2, "game_time": 2, "id": 9, "submission": 8}]
    )
    assert s.active["主"]["first_proof"] == dict(receipt=9, seq=2, unit="u", kind="native_echo")
    s.frame(3, seq=3, ended=True)
    assert any(w["first_proof"] and w["verdict"] == "unverified" for w in s.windows)


def test_late_reply_after_external_control_revision_is_rejected():
    p, s = replay_pipeline()
    p.on_raw_state(raw(state(t=1, units=[unit("u")])))
    old = event(s, "edit", team="主", action="工")
    p.control.revision += 1
    assert p.record_directive(old)["error"] == "stale"
    assert s.goal.plan == BASE and s.audit[-1]["reason"] == "control_revision"


def test_current_defensive_destination_survives_tactical_fallback_but_pressure_cannot_bypass_it():
    s = opened()
    s.frame(10, seq=1, danger=True)
    send(s, "insert", team="侦察", action="矿", until=18)
    send(s, "insert", team="后", action="停", until=18)
    send(s, "insert", team="经济", action="压", until=18)
    assert s.view()["live"] == {"侦察": "矿", "后": "停", "主": "家", "经济": "家"}
    assert not any(w["eligible"] and w["action"] == "压" for w in s.active.values())
    s.frame(18, seq=2, danger=True)
    assert s.view()["live"] == {"侦察": "探", "后": "家", "主": "家", "经济": "采"} and s.goal.plan == BASE


def test_manual_conflict_only_counts_bound_refs_and_excludes_player_actions():
    s = opened()
    send(s, "bind", team="主", refs=["u", "v"])
    s.frame(1, seq=1, danger=False, advance=True, alive={"u", "v", "y"}, leased={"u"})
    row = dict(event="submitted", seq=1, game_time=1, source="tactical", kind="attack", units=["u", "v", "y"], id=8)
    s.observe_receipts([{**row, "source": "player"}, row])
    assert s.disagreement_count == 1 and s.disagreements[-1]["units"] == ["u"]
    assert s.active["主"]["first_order"]["units"] == ["v"]
    send(s, "take", team="主")
    s.observe_receipts([{**row, "id": 9}])
    assert s.disagreements[-1]["units"] == ["u", "v"] and s.disagreements[-1]["reason"] == "manual"
    assert s.active["主"]["first_order"] is None
