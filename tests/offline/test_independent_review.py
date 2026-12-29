"""Updates to a pending bundle must never edit P1 or restart the old clock."""

from __future__ import annotations

import asyncio
import time
from threading import Event

import pytest

from agent.action_slots import ACTION_SYSTEM
from agent.preview_revision import route_review
from api.directives import PreviewBook
from planning.decision_context import ContextError
from tests.offline.test_async_directives import idle, ref, route
from tests.offline.test_semantic_preview import setup

MIX = "甲我来，乙队在原地歇口气15秒，主力这波去他们家找茬。"


def test_withdraw_preserves_unaffected_deadline_and_drops_old_draft():
    p, m, d = setup()
    s = p.control.session_id
    before = p.control.directives.store.snapshot(full=True)
    clock = [0.0]
    b = PreviewBook(d, m, clock=lambda: clock[0])
    start = route(b, s, 1, "甲去守家25秒，乙我带。")
    clock[0] = 31
    change = route(b, s, 2, "撤回乙的调整，甲照旧，主力这波护工。", draft_id=start["draft_id"])
    assert change["operations"] == [["temp", "甲", "家", "25秒"], ["temp", "主", "工", "这波"]]
    assert change["remaining_ms"] == 4000 and change["carried"] == ["甲"] and change["retired"] == ["乙"]
    assert change["draft_id"] != start["draft_id"] and not m.calls
    with pytest.raises(ContextError):
        b.poll(s, ref(start))
    clock[0] = 32
    latest = route(b, s, 3, "撤回主力，甲保留，乙队去侦察10秒。", draft_id=change["draft_id"])
    assert latest["operations"] == [["temp", "甲", "家", "25秒"], ["temp", "乙", "探", "10秒"]]
    assert latest["remaining_ms"] == 3000
    clock[0] = 35
    with pytest.raises(ContextError):
        b.poll(s, ref(latest))
    assert p.control.directives.store.snapshot(full=True) == before and not p.port.submitted


@pytest.mark.parametrize(
    "text", ["撤回主力，甲继续", "撤回甲，甲保留", "撤回甲，甲队守二矿10秒", "撤回丙的任务，主力待命15秒"]
)
def test_missing_or_conflicting_reference_is_not_treated_as_permission(text):
    p, m, d = setup()
    b = PreviewBook(d, m)
    s = p.control.session_id
    draft = route(b, s, 1, "甲队守家20秒，乙我来。")
    update = route(b, s, 2, text, draft_id=draft["draft_id"])
    assert not update["draft_id"] and update["status"] == "clarify"
    assert not p.port.submitted and not m.calls


@pytest.mark.parametrize(
    "say,ops",
    [
        ("别换方案，甲队去侦察8秒。", [["temp", "甲", "探", "8秒"]]),
        ("雷鸣就算了，乙我接手，甲这波守家。", [["take", "乙"], ["temp", "甲", "家", "这波"]]),
        ("原计划不变，乙队我带。", [["take", "乙"]]),
    ],
)
def test_withdraw_proposal_does_not_delete_saved_plan(say, ops):
    p, m, d = setup()
    b = PreviewBook(d, m)
    s = p.control.session_id
    before = p.control.directives.store.snapshot(full=True)
    data = route(b, s, 1, say)
    assert data["status"] == "review" and data["operations"] == ops
    assert data["retired"] == ["切换提议"] and not m.calls
    assert before == p.control.directives.store.snapshot(full=True)


@pytest.mark.parametrize(
    "say",
    [
        "如果不换方案，甲守家10秒呢？",
        "删除雷鸣，甲我来。",
        "我撤销甲队已经生效的任务。",
        "听说乙该让我手操，甲守家10秒。",
    ],
)
def test_keep_ambiguous_and_applied_commands_out_of_draft_patch(say):
    candidate = route_review(
        dict(say=say, current="磐石", plans=["雷鸣", "磐石"], roles={"乙": "工", "主": "家", "甲": "探"})
    )
    assert candidate.plan.route.reason != "scoped_patch" and not candidate.retired


class SplitModel:
    def __init__(self, slow="主", answer='["压"]'):
        self.started = Event()
        self.stop = Event()
        self.slow = slow
        self.answer = answer
        self.cancelled = Event()
        self.prompts = []

    async def complete_directive_async(self, prompt, system):
        assert system == ACTION_SYSTEM
        self.prompts.append(prompt)
        if self.slow in prompt:
            self.started.set()
            try:
                while not self.stop.is_set():
                    await asyncio.sleep(0.002)
            except asyncio.CancelledError:
                self.cancelled.set()
                return '["家"]'
            if self.answer is None:
                raise TimeoutError()
            return self.answer
        return '["停"]' if "乙" in prompt else '["压"]'


def progress(b, s, first):
    until = time.monotonic() + 4
    while time.monotonic() < until:
        data = b.poll(s, ref(first))
        if len(data["operations"]) == 2:
            return data
        time.sleep(0.003)
    raise AssertionError("independent response was not published")


@pytest.mark.parametrize("slow", ["乙", "主"])
def test_partial_results_are_published_separately_then_sorted(slow):
    p, _, d = setup()
    s = p.control.session_id
    m = SplitModel(slow, '["压"]' if slow == "主" else '["停"]')
    b = PreviewBook(d, m)
    try:
        first = route(b, s, 1, MIX)
        assert m.started.wait(3)
        half = progress(b, s, first)
        assert not half["draft_id"] and half["phase"] == "partial"
        assert len(half["unresolved"]) == 1 and slow in half["unresolved"][0]
        assert slow not in half["preserve"] and not p.port.submitted
    finally:
        m.stop.set()
        idle(b)
    final = b.poll(s, ref(first))
    assert final["operations"] == [["take", "甲"], ["temp", "乙", "停", "15秒"], ["temp", "主", "压", "这波"]]
    assert final["draft_id"] and len(m.prompts) == 2
    assert all("甲" not in p for p in m.prompts)


@pytest.mark.parametrize("bad", [None, '["?"]', '["take","甲"]', '["工","守"]', "无效"])
def test_one_failure_can_be_withdrawn_without_losing_the_sibling(bad):
    p, _, d = setup()
    s = p.control.session_id
    m = SplitModel(answer=bad)
    m.stop.set()
    b = PreviewBook(d, m)
    first = route(b, s, 1, MIX)
    idle(b)
    result = b.poll(s, ref(first))
    assert result["status"] == "clarify" and not result["draft_id"]
    assert len(result["operations"]) == 2 and result["checks"][-1]["state"] == "held"
    after = route(b, s, 2, "只撤回主力那条，其余保留。")
    assert after["status"] == "review" and after["operations"] == result["operations"]
    assert not after["can_dispatch"] and len(m.prompts) == 2 and not p.port.submitted


def test_withdraw_during_review_cancels_slow_job_before_rebinding():
    p, _, d = setup()
    s = p.control.session_id
    m = SplitModel()
    b = PreviewBook(d, m)
    try:
        first = route(b, s, 1, MIX)
        half = progress(b, s, first)
        latest = route(b, s, 2, "主力那条撤回，其余照旧。")
        assert latest["operations"] == half["operations"] and latest["carried"] == ["甲", "乙"]
        assert m.cancelled.wait(3)
    finally:
        m.stop.set()
        idle(b)
    with pytest.raises(ContextError):
        b.poll(s, ref(first))
    assert b.poll(s, ref(latest))["operations"] == [["take", "甲"], ["temp", "乙", "停", "15秒"]]
    assert not p.port.submitted


def test_a_live_selection_cannot_inherit_another_scope():
    p, m, d = setup()
    s = p.control.session_id
    b = PreviewBook(d, m)
    base = route(b, s, 1, "甲守家20秒，乙我带。")
    with pytest.raises(ContextError):
        route(b, s, 2, "甲撤回，乙保留", draft_id=base["draft_id"], selected=["u"])
    assert not m.calls


@pytest.mark.parametrize(
    "text,expected",
    [
        ("撤掉甲的守家，主力待命20秒。", [["take", "乙"], ["temp", "主", "停", "20秒"]]),
        ("甲队的临时安排取消，乙照旧。", [["take", "乙"]]),
        ("撤回甲和乙的两条，改成主力护工这波。", [["temp", "主", "工", "这波"]]),
        ("乙的手动接管撤回，主力这波侦察。", [["temp", "甲", "家", "20秒"], ["temp", "主", "探", "这波"]]),
        ("收回甲的侦察，乙继续。", [["clarify"]]),
        ("收回乙的临时任务，甲继续。", [["clarify"]]),
        ("取消乙和乙的两条，主力待命20秒。", [["clarify"]]),
        ("取消乙和主力，甲继续。", [["clarify"]]),
        ("撤回甲和乙，乙照旧。", [["clarify"]]),
        ("撤回乙的接管，甲继续，乙我来。", [["clarify"]]),
    ],
)
def test_tasks_are_bound_to_the_previous_subject_and_kind(text, expected):
    p, m, d = setup()
    b = PreviewBook(d, m)
    s = p.control.session_id
    first = route(b, s, 1, "甲队守家20秒，乙我来。")
    change = route(b, s, 2, text, draft_id=first["draft_id"])
    assert change["operations"] == expected
    assert bool(change["draft_id"]) == (expected != [["clarify"]])
    assert not p.port.submitted and not m.calls
