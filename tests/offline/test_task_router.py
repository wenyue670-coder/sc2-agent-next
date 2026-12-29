"""Bounded cancellation, task ownership, atomic merge and immutable long-term plans."""

from __future__ import annotations

import asyncio
import json
from threading import Event

import httpx
import pytest

from agent.action_slots import ACTION_SYSTEM, complete
from agent.llm import OpenAICompatibleLLMClient
from agent.task_router import plan
from api.directives import PreviewBook
from api.preview_workers import Cancellation, Superseded
from planning.decision_context import ContextError
from tests.offline.test_async_directives import idle, ref, route
from tests.offline.test_semantic_preview import setup

MIXED = "主力这波给挖矿的当保镖，甲队侦察10秒，乙队我来。"


def test_only_one_hole_leaves_process_and_order_is_preserved():
    p, m, d = setup('["工"]')
    sid = p.control.session_id
    frozen = p.control.directives.store.snapshot(full=True)
    book = PreviewBook(d, m)
    view = route(book, sid, 1, MIXED)
    assert view["phase"] == "partial" and not view["draft_id"] and view["unresolved"] == ["主力这波给挖矿的当保镖"]
    assert view["operations"] == [["temp", "甲", "探", "10秒"], ["take", "乙"]]
    assert "主" not in view["preserve"]
    idle(book)
    result = book.poll(sid, ref(view))
    assert len(m.calls) == 1 and m.calls[0][1] == ACTION_SYSTEM
    assert m.calls[0][0] == view["unresolved"][0]
    assert result["operations"] == [["temp", "主", "工", "这波"], *view["operations"]] and result["draft_id"]
    assert not result["can_dispatch"] and not result["memory_write"]
    assert p.control.directives.store.snapshot(full=True) == frozen and not p.port.submitted


def test_multi_hole_reverse_response_orders_and_local_slots_preserved():
    row = dict(say="主力这波盯着工人点，乙归我，甲队出去摸个底30秒。", roles={"甲": "探", "乙": "工", "主": "家"})
    picked = plan(row)
    assert len(picked.holes) == 2
    data = json.loads(picked.prompt(row)[0])
    assert len(data) == 2 and "乙" not in str(data)
    response = picked.resolve(row, '[[2,["temp","甲","探","30秒"]],[1,["temp","主","工","这波"]]]')
    assert response["operations"] == [["temp", "主", "工", "这波"], ["take", "乙"], ["temp", "甲", "探", "30秒"]]


@pytest.mark.parametrize(
    "answer",
    [
        [["take", "主"]],
        [["give", "甲"]],
        [["edit", "主", "工"]],
        [["cancel", "主"]],
        [["temp", "乙", "家", "这波"]],
        [["temp", "主", "工", "10秒"]],
        [["temp", "主", "攻", "这波"]],
        [["temp", "主", "工", "这波"], ["take", "甲"]],
        [["confirm"]],
        [["clarify"]],
        "[]",
        "broken",
        '[[1,["temp","主","工","这波"]],[1,["take","乙"]]]',
        TimeoutError(),
    ],
)
def test_bad_or_invented_partial_result_never_becomes_a_draft(answer):
    p, m, d = setup(answer)
    b = PreviewBook(d, m)
    sid = p.control.session_id
    preview = route(b, sid, 1, MIXED)
    idle(b)
    result = b.poll(sid, ref(preview))
    assert result["status"] == "clarify" and not result["draft_id"]
    assert not result["can_dispatch"] and not result["memory_write"] and not p.port.submitted


@pytest.mark.parametrize(
    "text",
    [
        "甲队我来，等等，甲这波守家。",
        "甲先探路10秒，乙再去家里站岗30秒。",
        "你说甲我来，乙队守家10秒会不会更好？",
        "有人说甲我指挥，乙队这波探路。",
        "要是听到警报，甲我管，乙这波待命。",
        "甲这波守家，乙队这阵护工，算了。",
        "甲我带，乙队去守家10秒，然后主力压上。",
        "甲我带，乙和甲一样。",
    ],
)
def test_dependencies_stay_together(text):
    d = plan(dict(say=text, roles={"甲": "家", "乙": "探", "主": "工"}))
    assert d.route.mode == "wait" and not d.holes


def test_cancelled_before_registration_never_starts():
    signal = Cancellation()
    signal.cancel()
    with pytest.raises(Superseded):
        signal.request(object(), "", "", 8)


class Delayed:
    def __init__(self):
        self.entered = Event()
        self.cancelled = Event()
        self.finished = Event()

    async def complete_directive_async(self, prompt, system):
        self.entered.set()
        try:
            await asyncio.sleep(8)
        except asyncio.CancelledError:
            self.cancelled.set()
            # An unruly transport may suppress cancellation and deliver a stale valid answer.
            return '[[1,["temp","主","工","这波"]]]'
        finally:
            self.finished.set()


@pytest.mark.parametrize("event", ["switch", "withdraw", "clear", "expired", "revision", "takeover"])
def test_late_even_if_client_swallows_cancellation(event):
    p, _, d = setup()
    clock = [0.0]
    model = Delayed()
    sid = p.control.session_id
    b = PreviewBook(d, model, clock=lambda: clock[0])
    view = route(b, sid, 1, MIXED)
    assert model.entered.wait(4)
    if event == "clear":
        b.discard(sid, 1)
    elif event == "expired":
        clock[0] = 36
    elif event == "revision":
        p.latest_state["control_revision"] += 1
    else:
        cmd = {"switch": "好", "withdraw": "算了，这句不算", "takeover": "甲我来"}[event]
        now = route(b, sid, 2, cmd)
        assert (
            now["phase"] == "final"
            and now["status"] == {"withdraw": "withdrawn", "switch": "clarify", "takeover": "review"}[event]
        )
    with pytest.raises(ContextError):
        b.poll(sid, ref(view))
    assert model.cancelled.wait(3) and model.finished.wait(3)
    idle(b)
    with pytest.raises(ContextError):
        b.poll(sid, ref(view))
    assert not p.port.submitted


def test_duplicate_current_request_does_not_abort_or_schedule_twice():
    p, _, d = setup()
    m = Delayed()
    b = PreviewBook(d, m)
    sid = p.control.session_id
    view = route(b, sid, 1, MIXED)
    assert m.entered.wait(3)
    assert route(b, sid, 1, MIXED)["ticket"] == view["ticket"]
    assert not m.cancelled.is_set()
    b.discard(sid, 1)
    idle(b)
    assert m.cancelled.is_set()


def test_http_transport_closes_before_worker_released():
    started = Event()
    closed = Event()

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            assert request.url.path == "/v1/chat/completions"
            assert "甲" not in json.loads(request.content)["messages"][-1]["content"]
            started.set()
            await asyncio.sleep(8)
            raise AssertionError("not cancelled")

        async def aclose(self):
            closed.set()

    model = OpenAICompatibleLLMClient(api_key="local", base_url="https://invalid.test/v1", transport=Transport())
    p, _, d = setup()
    sid = p.control.session_id
    b = PreviewBook(d, model)
    route(b, sid, 1, MIXED)
    assert started.wait(4)
    b.discard(sid, 1)
    assert closed.wait(2)
    idle(b)
    assert b.workers.active == 0


def test_clear_before_third_turn_cannot_cancel_newer_transport():
    p, _, d = setup()
    sid = p.control.session_id
    m = Delayed()
    b = PreviewBook(d, m)
    route(b, sid, 5, MIXED)
    assert m.entered.wait(3)
    b.discard(sid, 4)
    assert not m.cancelled.is_set()
    b.discard(sid, 5)
    idle(b)
    assert m.cancelled.is_set()


@pytest.mark.parametrize("label", ['["工","停"]', '[""]', "[4]", '["压","压","矿"]', '{"i":1}', '["确认"]'])
def test_bad_action_only_cannot_control_the_team(label):
    p, m, d = setup(label)
    s = p.control.session_id
    b = PreviewBook(d, m)
    r = route(b, s, 1, MIXED)
    idle(b)
    v = b.poll(s, ref(r))
    assert v["status"] == "clarify" and not v["draft_id"] and len(m.calls) == 1


def test_explicit_uncertainty_can_only_fill_missing_slots():
    row = dict(say=MIXED, roles={"甲": "探", "乙": "工", "主": "家"})
    decision = plan(row)

    def try_reply(ops):
        queue = iter(['["?"]', json.dumps([[1, *ops]], ensure_ascii=False)])
        return complete(decision, row, lambda *_: next(queue))

    right = [["temp", "主", "工", "这波"], ["temp", "甲", "探", "10秒"], ["take", "乙"]]
    result, mode = try_reply(right)
    assert result["operations"] == right and mode == "context"
    assert try_reply([*right[:2], ["give", "乙"]])[0]["status"] == "clarify"
    assert try_reply([["temp", "主", "工", "10秒"], *right[1:]])[0]["status"] == "clarify"
    assert try_reply([["take", "主"], *right[1:]])[0]["status"] == "clarify"


def test_supersession_during_first_label_prevents_second_call():
    class Abort:
        def __init__(self):
            self.calls = 0
            self.enter = Event()

        async def complete_directive_async(self, *args):
            self.calls += 1
            self.enter.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                return '["?"]'

    p, _, d = setup()
    s = p.control.session_id
    m = Abort()
    b = PreviewBook(d, m)
    route(b, s, 1, MIXED)
    assert m.enter.wait(2)
    route(b, s, 2, "算了，刚才那句不算")
    idle(b)
    assert m.calls == 1 and not p.port.submitted


def test_standalone_owner_not_blocked_by_an_earlier_unresolved_turn():
    from agent.turn_plan import current_plan

    q = dict(current="旧", roles={"甲": "家", "乙": "探"}, previous=["能不能先换个方案"])
    assert current_plan(dict(q, say="甲我来，乙照旧。")).route.ops == [["take", "甲"]]
    for text in ("如果甲我来，乙照旧。", "甲我来，不对，乙我来。", "甲我来，乙也一样。"):
        assert current_plan(dict(q, say=text)).route.mode == "wait"


@pytest.mark.parametrize("token", ["工", "家", "矿", "探", "压", "采", "产", "停"])
def test_exact_single_enum_is_bound_to_the_original_team_and_time(token):
    from agent.turn_plan import complete

    row = dict(say=MIXED, roles={"主": "家", "乙": "工", "甲": "探"})
    view, _ = complete(plan(row), row, lambda *_: token)
    assert view["operations"][0] == ["temp", "主", token, "这波"]
    assert not view["memory_write"]


@pytest.mark.parametrize("token", ["压，立即执行", "压工", "先压", "[压]", "甲", "攻", "停。", "压\n工"])
def test_bare_enum_never_extracts_arbitrary_prose(token):
    p, m, d = setup(token)
    sid = p.control.session_id
    b = PreviewBook(d, m)
    first = route(b, sid, 1, MIXED)
    idle(b)
    final = b.poll(sid, ref(first))
    assert final["status"] == "clarify" and final["draft_id"] is None
