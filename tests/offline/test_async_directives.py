"""Races use events, never assume that a model has finished after a fixed delay."""

from __future__ import annotations

import time
from threading import Event

import pytest
from fastapi.testclient import TestClient

from agent.local_preview import local
from api import create_app
from api.directives import PollInput, PreviewBook, PreviewInput
from planning.decision_context import ContextError
from tests.offline.test_semantic_preview import observe, post, setup


def route(book, sid, turn, message="这时候要是切雷鸣行不行，等会我再说", **kw):
    return book.preview(sid, str(turn), PreviewInput(message=message, turn=turn, **kw), async_mode=True)


def ref(view):
    return PollInput(turn=view["source_turn"], ticket=view["ticket"])


def idle(book):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        with book.workers.lock:
            if not book.workers.active:
                return
        time.sleep(0.002)
    raise AssertionError("workers did not drain")


def blocked():
    started, release = Event(), Event()

    def wait():
        started.set()
        assert release.wait(15)
        return [["run", "雷鸣"]]

    return started, release, wait


def test_provisional_not_approvable_and_immutable_after_withdrawal():
    entered, release, slow = blocked()
    p, m, d = setup(slow, opening=False)
    sid = p.control.session_id
    before = p.control.directives.store.snapshot(full=True)
    b = PreviewBook(d, m)
    try:
        a = route(b, sid, 1, "先把经济养起来")
        assert entered.wait(3)
        assert a["phase"] == "provisional" and not a["draft_id"]
        assert a["operations"] == [["open", "经"]] and not a["memory_write"]
        assert route(b, sid, 1, "先把经济养起来")["ticket"] == a["ticket"]
        assert route(b, sid, 2, "好")["status"] == "clarify"
        now = route(b, sid, 3, "算了，刚才那句不算")
        assert now["status"] == "withdrawn" and now["route"] == "direct"
        with pytest.raises(ContextError):
            b.poll(sid, ref(a))
    finally:
        release.set()
        idle(b)
    assert b.poll(sid, ref(now))["status"] == "withdrawn"
    assert before == p.control.directives.store.snapshot(full=True) and not p.port.submitted
    assert len(m.calls) == 1


def test_coalesce_burst_actual_two_workers_and_no_revived_job():
    start1, go1, one = blocked()
    start2, go2, two = blocked()
    p, m, d = setup(one, two, [["ask"]])
    sid = p.control.session_id
    b = PreviewBook(d, m)
    try:
        first = route(b, sid, 1)
        assert start1.wait(3)
        second = route(b, sid, 2)
        assert start2.wait(3)
        for i in range(3, 24):
            last = route(b, sid, i, f"如果第{i}次还要切雷鸣的话呢")
        assert len(m.calls) == 2
        assert not last["draft_id"] and last["phase"] == "waiting"
        for old in first, second:
            with pytest.raises(ContextError):
                b.poll(sid, ref(old))
        assert b.discard(sid, 11)["ok"]
        assert b.poll(sid, ref(last))["phase"] == "waiting"
    finally:
        go2.set()
        go1.set()
        idle(b)
    assert len(m.calls) == 3
    row = m.calls[-1][0]
    assert "第23次" in row["say"] and len(row["previous"]) == 2 and "draft" not in row
    assert b.poll(sid, ref(last))["status"] == "question"


@pytest.mark.parametrize(
    "event", ["wall", "game", "revision", "end", "wrong_session", "discard", "selection", "reversal"]
)
def test_poll_rechecks_staleness_both_during_and_after_completion(event):
    start, go, slow = blocked()
    p, m, d = setup(slow)
    sid = p.control.session_id
    clock = [4]
    b = PreviewBook(d, m, clock=lambda: clock[0])
    try:
        first = route(b, sid, 1, selected=["u"])
        assert start.wait(3)
        if event == "wall":
            clock[0] += 35
        elif event == "game":
            observe(p, 47)
        elif event == "revision":
            p.latest_state["control_revision"] += 1
        elif event == "end":
            p.port.last_result = "Victory"
            observe(p, 2)
        elif event == "wrong_session":
            p.control.session_id = "new"
            observe(p, 2)
        elif event == "selection":
            route(b, sid, 2, "我自己来", selected=["v"])
        elif event == "reversal":
            observe(p, 0)
        elif event == "discard":
            b.discard(sid, 1)
            with pytest.raises(ContextError):
                route(b, sid, 1, "重试慢请求")
        with pytest.raises(ContextError):
            b.poll(sid, ref(first))
    finally:
        go.set()
        idle(b)
    with pytest.raises(ContextError):
        b.poll(sid, ref(first))


@pytest.mark.parametrize(
    "answer,status",
    [(TimeoutError(), "clarify"), ("oops", "clarify"), ([["open", "守"]], "review"), ([["take", "甲"]], "clarify")],
)
def test_reconcile_or_hold_unexpected_scope_and_failure(answer, status):
    p, m, d = setup(answer, opening=False)
    b = PreviewBook(d, m)
    sid = p.control.session_id
    start = route(b, sid, 1, "先把经济养起来")
    idle(b)
    final = b.poll(sid, ref(start))
    assert final["corrected"] and final["status"] == status and final["phase"] == "final"
    assert not final["memory_write"] and not final["can_dispatch"]
    if status == "clarify":
        assert not final["draft_id"]


def test_new_invalid_draft_retires_old_reply_and_check_cannot_revive():
    p, m, d = setup()
    sid = p.control.session_id
    b = PreviewBook(d, m)
    one = route(b, sid, 1, "甲我来")
    assert one["draft_id"]
    with pytest.raises(ContextError):
        route(b, sid, 2, "行", draft_id="bogus")
    with pytest.raises(ContextError):
        b.poll(sid, ref(one))
    with pytest.raises(ContextError):
        b.preview(sid, "late", PreviewInput(turn=3, message="check", draft_id=one["draft_id"]), check=True)
    assert not m.calls


def test_local_natural_confirmation_cannot_renew_or_write():
    p, m, d = setup()
    sid = p.control.session_id
    before = p.control.directives.store.snapshot(full=True)
    clock = [0.0]
    b = PreviewBook(d, m, clock=lambda: clock[0])
    first = route(b, sid, 1, "甲我来")
    clock[0] += 34
    last = route(b, sid, 2, "对，就是这个意思。", draft_id=first["draft_id"])
    assert last["acknowledges"] == first["draft_id"] and last["remaining_ms"] <= 1000
    assert not m.calls and not p.port.submitted
    assert before == p.control.directives.store.snapshot(full=True)
    clock[0] += 2
    with pytest.raises(ContextError):
        b.poll(sid, ref(last))


def test_http_poll_is_bound_to_turn_and_session_and_control():
    p, m, d = setup()
    sid = p.control.session_id
    with TestClient(create_app(d, llm_client=m), base_url="http://127.0.0.1:8000") as c:
        result = post(c, p, "甲我来", url="route").json()
        headers = {"X-SC2-Session": sid, "X-SC2-Request": "read"}

        def request(data, path="poll", h=None):
            return c.post("/api/directives/" + path, json=data, headers=h or headers)

        payload = ref(result).model_dump()
        for change in [dict(turn=2), dict(ticket="a" * 32)]:
            assert request(dict(payload, **change)).status_code == 409
        assert request(payload, h={"X-SC2-Session": "other", "X-SC2-Request": "read"}).status_code == 409
        assert request(payload, h={"X-SC2-Session": sid}).status_code == 409
        assert request(dict(payload, confirmed=True)).status_code == 422
        assert request(payload).json()["draft_id"] == result["draft_id"]
        assert request({"turn": 1}, "discard").json()["ok"]
        assert request(payload).status_code == 409
        assert post(c, p, "甲我来", url="route", key="retry").status_code == 409
        assert not p.port.submitted and not m.calls


@pytest.mark.parametrize(
    "say",
    [
        "他说甲我来",
        "要是把乙给我，那还会侦察吗？",
        "不是说要接管，我是打个比方",
        "等我说好再用雷鸣",
        "先别切，不对，还是等我说",
    ],
)
def test_untrusted_indirect_speech_is_not_a_local_command(say):
    route = local(dict(say=say, current="磐石", plans=["雷鸣", "磐石"], roles={"甲": "探", "乙": "工"}))
    assert not (route.mode == "direct" and route.ops[0][0] not in {"ask", "clarify"})
