"""P3 uses the game pipeline and recording ports, never an SC2 process or remote service."""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from pydantic import ValidationError

from agent.action_slots import ACTION_SYSTEM
from api.combined_review import BATCH_SYSTEM, decode_batch
from api.game_agent import GameAgent
from core.directive_coordinator import seconds
from planning.decision_context import ContextError
from tests.offline.test_async_directives import idle
from tests.offline.test_independent_review import MIX
from tests.offline.test_semantic_preview import observe, setup
from tests.support import directive_scenarios as demo

accept = demo.accept
settle = demo.settle


def agent(*answers, **kw):
    p, m, _ = setup(*answers)
    return GameAgent(p, m, **kw), p, m


def test_pipeline_defends_and_preserves_old_training_signal_and_goal():
    result = demo.production_case()
    assert result["orders"] == 2 and result["final"]["status"] == "completed"
    assert [r["observed"] for r in result["progress"]] == [0, 0, 1, 2, 2]


def test_press_has_to_remove_manual_units_even_after_regroup():
    old = demo.combat_case(False)
    active = demo.combat_case()

    def at(result, t):
        return next(x for x in result["rows"] if x["t"] == t)

    assert len(at(old, 36)["sent"]) == 36
    assert set(at(old, 36)["sent"]) - set(at(active, 36)["sent"]) == {"m100", "m101"}
    assert at(active, 11)["sent"] == at(old, 11)["sent"]
    assert all(r["mode"] == "advance" for r in active["rows"] if r["sent"])
    assert at(active, 14)["alarm"] and at(active, 14)["human"] == ["主"]
    assert at(active, 70)["duty"] == {"主": "压"} and not at(active, 70)["human"]


def test_scope_with_training_keeps_long_term_goal_while_other_task_is_pending():
    a, p, m = agent()
    old = a.status()["goals"]
    r = a.propose("甲去守家25秒，乙我带。", turn=1)
    r2 = a.propose("撤回乙的调整，甲照旧，主力这波护工。", turn=2, draft_id=r["draft_id"])
    assert not r2["confirmation"] and r2["blocked_reason"]
    assert a.status()["goals"] == old
    r3 = a.propose("撤回主力，甲保留，乙队去侦察10秒。", turn=3, draft_id=r2["draft_id"])
    assert r3["confirmation"]
    accept(a, r3)
    assert a.status()["goals"]["live"] == {"甲": "家", "乙": "探", "主": "家"}
    observe(p, 13)
    assert a.status()["goals"]["live"] == {"甲": "家", "乙": "工", "主": "家"}
    observe(p, 27)
    assert a.status()["goals"]["live"] == old["long"] and not p.port.submitted
    assert not m.calls


def test_atomic_validation_does_not_half_commit_a_take():
    a, p, m = agent()
    v = a.status()["goals"]
    with p._mutex, pytest.raises(ContextError):
        a.coordinator.commit(
            [dict(cmd="take", team="甲"), dict(cmd="insert", team="不存在", action="工", until=44.0)], v["version"]
        )
    assert a.status()["goals"] == v


def test_server_ignores_modified_response_and_rejects_extra_payload():
    a, p, m = agent()
    r = a.propose("甲去守家25秒，乙我带。", turn=1)
    r["operations"][0] = ["cancel", "甲"]
    r["changes"].clear()
    with pytest.raises(ValidationError):
        a.confirm(dict(r["confirmation"], operations=r["operations"]), request_id="x")
    accepted = accept(a, r)
    assert accepted["assignments"]["live"]["甲"] == "家" and accepted["assignments"]["human"] == ["乙"]
    with pytest.raises(ContextError):
        a.confirm(r["confirmation"], request_id="other")
    assert accept(a, r) == accepted and not p.port.submitted


def test_stale_unconfirmed_or_older_draft_cannot_override():
    now = [0.0]
    a, p, _ = agent(clock=lambda: now[0])
    old = a.status()["goals"]
    first = a.propose("甲去守家25秒，乙我带。", turn=1)
    other = a.propose("甲去侦察15秒，乙我带。", turn=2)
    with pytest.raises(ContextError):
        accept(a, first)
    now[0] = 35
    with pytest.raises(ContextError):
        accept(a, other)
    assert a.status()["goals"] == old


def test_control_revision_change_same_frame_requires_revalidation():
    a, p, _ = agent()
    view = a.propose("甲去守家25秒，乙我带。", turn=1)
    p.control.revision += 1
    with pytest.raises(ContextError):
        accept(a, view)
    assert not a.status()["goals"]["human"]


def test_actual_units_do_not_expand_from_selection_to_squad():
    a, p, m = agent([["take", "选中"]], [["give", "选中"]])
    a.bind("甲", ["u", "v"], basis=a.status()["goals"]["version"])
    view = settle(a, a.propose("刚框的这个我来操作。", turn=1, selected=["u"]))
    assert view["confirmation"], view
    with pytest.raises(ContextError):
        a.confirm(view["confirmation"], selected=["v"], request_id="x")
    accept(a, view)
    s = a.status()["goals"]
    assert s["tasks"]["甲"]["available"] == ["v"] and s["individual"] == ["u"] and not s["human"]
    next_view = settle(a, a.propose("刚才选中的兵还给你。", turn=2, selected=["u"]))
    accept(a, next_view)
    assert a.status()["goals"]["tasks"]["甲"]["available"] == ["u", "v"]


def test_finish_only_the_active_temporary_ticket():
    a, p, _ = agent()
    accept(a, a.propose("甲去守家25秒，乙我带。", turn=1))
    s = a.status()["goals"]
    with pytest.raises(ContextError):
        a.finish_temporary("甲", "wrong", basis=s["version"])
    a.finish_temporary("甲", s["insertions"]["甲"][0], basis=s["version"])
    assert a.status()["goals"]["live"]["甲"] == "探" and a.status()["goals"]["human"] == ["乙"]


def test_simultaneous_confirmations_cannot_duplicate_training():
    a, p, port, _ = demo.build_production()
    v = a.propose("补两个枪兵，等我通知再守家。", turn=1)
    assert v.get("confirmation")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: accept(a, v), range(8)))
    assert all(x == results[0] for x in results)
    assert len(port.of_kind("train")) == 1
    assert a.status()["mission"]["steps"][0]["queued"] == 1
    r = a.propose("补两个枪兵。", turn=2)
    with pytest.raises(ContextError):
        accept(a, r)
    with pytest.raises(ContextError):
        a.signal("someone-elses-task", cancel=True)
    a.signal(results[0]["plan_id"], cancel=True)
    assert a.status()["mission"]["status"] == "cancelled"
    assert len(port.of_kind("train")) == 1


def test_unexpressed_condition_never_silently_authorizes_an_attack():
    a, _, port, _ = demo.build_production()
    x = settle(a, a.propose("这回主动出点难题给人家，等我喊行才出门。", turn=1))
    assert not x["confirmation"] and x["blocked_reason"]
    assert not a.status()["goals"]["opening"] and not port.submitted


def test_discard_interrupts_a_delayed_model_request():
    class Late:
        def __init__(self):
            self.started = Event()

        async def complete_directive_async(self, prompt, system):
            self.started.set()
            try:
                await asyncio.sleep(4)
            except asyncio.CancelledError:
                return '[[1,["take","甲"]]]'

    p, _, _ = setup()
    client = Late()
    a = GameAgent(p, client)
    v = a.propose("我在想石榴能不能用上，先别急着定。", turn=1)
    assert client.started.wait(2) and v["confirmation"] is None
    a.discard(1)
    idle(a.book)
    with pytest.raises(ContextError):
        a.poll(1, v["ticket"])
    assert not a.status()["goals"]["human"]


@pytest.mark.parametrize(
    "text,s", [("三十秒", 30), ("半分钟", 30), ("2分钟", 120), ("十秒钟", 10), ("这波", None), ("0秒", None)]
)
def test_exact_durations(text, s):
    if s is not None:
        assert seconds(text) == s
    else:
        with pytest.raises(ContextError):
            seconds(text)


def test_verify_batch_numbering():
    assert decode_batch('[[1,"家"],[2,"探"],[1,"工"],[true,"工"],[4,"压"]]', {1, 2}) == {2: "探"}


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('[[2,"压"],[1,"停"]]', 1),
        ('[[2,"压"]]', 2),
        ('[[1,"家"],[2,"压"],[1,"工"]]', 2),
        ('[[1,"?"],[2,"压"]]', 1),
    ],
)
def test_merge_then_retry_only_the_broken_item(raw, expected):
    class Labels:
        def __init__(self):
            self.calls = []

        async def complete_directive_async(self, prompt, system):
            self.calls.append(json.loads(prompt))
            if system == BATCH_SYSTEM:
                return raw
            assert system == ACTION_SYSTEM and json.loads(prompt) == ["乙队在原地歇口气15秒"]
            return '["停"]'

    p, _, _ = setup()
    client = Labels()
    a = GameAgent(p, client)
    result = settle(a, a.propose(MIX, turn=1))
    assert len(client.calls) == expected and client.calls[0][0][0] == 1
    assert result["operations"][-1] == ["temp", "主", "压", "这波"]
    if "?" in raw:
        assert not result["confirmation"] and len(result["operations"]) == 2
    else:
        assert result["operations"][1] == ["temp", "乙", "停", "15秒"]
    assert not p.port.submitted


def test_agent_closes_on_game_end_and_rejects_old_references():
    a, p, _ = agent()
    v = a.propose("甲去守家25秒，乙我带。", turn=1)
    p.port.last_result = "Victory"
    with pytest.raises(ContextError):
        accept(a, v)
    assert not p.control.directives.store.human


def test_production_draft_loses_ownership_on_new_turn():
    a, p, port, _ = demo.build_production()
    v = a.propose("补两个枪兵。", turn=1)
    new = a.propose("这盘我想攀科技树的，先把挣钱那摊子铺开。", turn=2)
    with pytest.raises(ContextError):
        accept(a, v)
    assert accept(a, new)["assignments"]["long"] == {"运营": "采"}
    assert not port.submitted


def test_agent_rejects_reset_lifecycle_same_session():
    a, p, _ = agent()
    v = a.propose("甲去守家25秒，乙我带。", turn=1)
    observe(p, 8)
    observe(p, 1)
    with pytest.raises(ContextError):
        accept(a, v)
    assert not p.port.submitted


def test_live_port_cannot_be_swapped_in_after_review():
    a, p, port, _ = demo.build_production()
    v = a.propose("补两个枪兵。", turn=1)
    p.port = type(port)()
    with pytest.raises(ContextError):
        accept(a, v)
    assert not p.port.submitted and not port.submitted
